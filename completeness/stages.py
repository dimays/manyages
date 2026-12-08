"""A branch's quiz, built in stages (ADR 0055), so the one rate-limited service never holds up the rest.

A quiz needs about 17 requests an anchor (completeness/quiz.py). They go to three services that behave differently:

- the **Wikidata Query Service** (SPARQL): slow when busy, with a budget of query time a minute per client, and a 429
  with Retry-After once it is spent. The template queries and the `linked` detail queries go here.
- the **MediaWiki and Wikibase APIs** (en.wikipedia.org, www.wikidata.org): fast and sturdy, with maxlag. The
  anchor's article and its links, and the chosen items' labels, go here.
- **our database**: planning, choosing and writing the quiz.

So each request is a `QuizQuery` row that keeps its answer, and two jobs share the work:

- `completeness_quiz` (hourly, `run`): plans the stalest branches (`plan`), reads their links (the `wiki` lane), adds
  the `linked` requests those links call for, and builds every quiz whose requests have all settled (`build`). It
  makes no query-service request, so it is quick and nothing it does waits on that service.
- `completeness_wdqs` (every 30 minutes, `wdqs_slice`): asks the waiting query-service requests one at a time, for
  at most WDQS_SLICE_SECONDS, and stops at once when the service says to slow down, closing the shared gate
  (ingest.wikidata.WdqsBusy) for every job until its Retry-After has passed.

A failed request waits RETRY_HOURS and is given up after MAX_ATTEMPTS; a quiz is built without it, and says so
(`BranchQuiz.missing`). Requests are shared by every branch that asks the same thing and reused for QUIZ_TTL_DAYS.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from datetime import timedelta

from django.db.models import Count, F, Q
from django.utils import timezone

from ingest import wikidata

from . import quiz, rules
from .models import BranchQuiz, QuizQuery

S, L = QuizQuery.Status, QuizQuery.Lane


def key_of(lane: str, text: str) -> str:
    return hashlib.sha1(f"{lane}\n{text}".encode()).hexdigest()


# ── planning ──

def want(lane: str, anchor: str, template: str, text: str, *, now) -> QuizQuery:
    """The request, created if new. One settled more than QUIZ_TTL_DAYS ago is asked again (a given-up one gets its
    attempts back): a new build gets fresh answers, while branches built the same month share them."""
    u, created = QuizQuery.objects.get_or_create(key=key_of(lane, text), defaults=dict(
        lane=lane, anchor=anchor, template=template, text=text, wanted_at=now))
    if created:
        return u
    u.wanted_at = now
    fields = ["wanted_at"]
    if u.status != S.PENDING and (u.settled_at is None or u.settled_at < now - timedelta(days=rules.QUIZ_TTL_DAYS)):
        u.status, u.attempts, u.next_try_at, u.last_error = S.PENDING, 0, None, ""
        fields += ["status", "attempts", "next_try_at", "last_error"]
    u.save(update_fields=fields)
    return u


def plan(branch, *, now, today) -> BranchQuiz | None:
    """The branch's next build: its anchors, its span and the requests they need (the `linked` ones come once its
    links are read). None for a branch with no mapped item."""
    anchors = quiz.anchors(branch)
    if not anchors:
        return None
    start, end = quiz.span_of(branch.start, branch.end, today)
    keys = []
    for a in anchors:
        keys += [want(L.WDQS, a, name, text, now=now).key for name, text in quiz.queries(a, start, end).items()]
        keys.append(want(L.WIKI, a, "links", a, now=now).key)
    bq, _ = BranchQuiz.objects.update_or_create(branch=branch, defaults=dict(
        status=BranchQuiz.Status.WAITING, anchors=anchors, start=start, end=end, keys=keys, planned_at=now))
    return bq


def stale(*, now, branches: list[str] | None = None):
    """Published, mapped branches outside the exempt regions whose quiz is missing, older than QUIZ_TTL_DAYS or made
    by older rules, missing first, then oldest; not those already waiting. `branches`: these slugs, as they are."""
    from django.db.models import Exists, OuterRef

    from ingest.models import BranchEntity
    from timeline.models import Branch

    mapped = BranchEntity.objects.filter(branch=OuterRef("pk")).exclude(role="member")
    qs = Branch.objects.filter(Exists(mapped), status="published").exclude(region__slug__in=rules.EXEMPT_REGIONS)
    if branches:
        return qs.filter(slug__in=branches).order_by("slug")
    old = Q(quiz_state__built_at__lt=now - timedelta(days=rules.QUIZ_TTL_DAYS)) | ~Q(quiz_state__quiz_version=rules.QUIZ_VERSION)
    due = Q(quiz_state__isnull=True) | (Q(quiz_state__status=BranchQuiz.Status.BUILT) & old)
    return qs.filter(due).order_by(F("quiz_state__built_at").asc(nulls_first=True), "slug")


def backlog() -> int:
    return QuizQuery.objects.filter(lane=L.WDQS, status=S.PENDING).count()


# ── answering a request ──

def _due(lane: str, now):
    return (QuizQuery.objects.filter(lane=lane, status=S.PENDING).filter(Q(next_try_at__isnull=True) | Q(next_try_at__lte=now))
            .order_by("id"))


def settle(u: QuizQuery, rows: list, *, now, ms: int | None = None):
    u.status, u.rows, u.attempts, u.last_error, u.next_try_at, u.settled_at, u.last_ms = S.OK, rows, 0, "", None, now, ms
    u.save(update_fields=["status", "rows", "attempts", "last_error", "next_try_at", "settled_at", "last_ms"])


def failed(u: QuizQuery, exc: Exception, *, now, ms: int | None = None) -> bool:
    """Count a failure: the request waits RETRY_HOURS, or is given up after MAX_ATTEMPTS. → True when given up."""
    u.attempts += 1
    u.last_error, u.last_ms = f"{type(exc).__name__}: {exc}"[:300], ms
    if u.attempts >= rules.MAX_ATTEMPTS:
        u.status, u.next_try_at, u.settled_at = S.GIVEN_UP, None, now
    else:
        u.next_try_at = now + timedelta(hours=rules.RETRY_HOURS[min(u.attempts, len(rules.RETRY_HOURS)) - 1])
    u.save(update_fields=["attempts", "last_error", "last_ms", "status", "next_try_at", "settled_at"])
    return u.status == S.GIVEN_UP


def read_links(fetcher, u: QuizQuery, *, counts) -> list[str]:
    """A `links` request: the anchor's English Wikipedia article (Wikibase API), then the QIDs it links (MediaWiki)."""
    title = wikidata.entity_labels(fetcher, [u.anchor], counts=counts).get(u.anchor, ("", ""))[1]
    return quiz.article_links(fetcher, title, counts=counts) if title else []


def wiki_lane(fetcher, *, now, counts, limit: int = rules.WIKI_PER_RUN, keys=None, check_stop=lambda: None):
    """Answer due `wiki` requests (`keys`: only these)."""
    qs = _due(L.WIKI, now)
    for u in (qs.filter(key__in=keys) if keys is not None else qs)[:limit]:
        check_stop()
        t = time.monotonic()
        try:
            rows = read_links(fetcher, u, counts=counts)
        except Exception as exc:  # noqa: BLE001 — one request's failure waits its turn; the others go on
            counts["wiki.given_up" if failed(u, exc, now=now) else "wiki.failed"] += 1
            continue
        settle(u, rows, now=now, ms=int((time.monotonic() - t) * 1000))
        counts["wiki.answered"] += 1


def wdqs_slice(fetcher, *, now_fn=timezone.now, clock=time.monotonic, counts, keys=None, seconds=rules.WDQS_SLICE_SECONDS,
               limit=rules.WDQS_SLICE_QUERIES, check_stop=lambda: None, log=lambda msg: None):
    """Ask due query-service requests, one at a time, oldest first (`keys`: only these), until the slice's time or
    count is spent, none is due, or the service says to slow down."""
    if until := wikidata.wdqs_closed_until(now_fn()):
        counts["wdqs.gate_closed"] += 1
        log(f"the query service asked us to wait until {until:%H:%M:%S} UTC: nothing asked")
        return
    t0 = clock()
    asked = 0
    while asked < limit and clock() - t0 < seconds:
        check_stop()
        now = now_fn()
        qs = _due(L.WDQS, now)
        u = (qs.filter(key__in=keys) if keys is not None else qs).first()
        if u is None:
            break
        asked += 1
        t = clock()
        try:
            rows = wikidata._sparql(fetcher, u.text, retries=0)
        except wikidata.WdqsBusy as exc:
            counts["wdqs.busy"] += 1
            log(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 — a timeout or a 5xx: this request waits; the next may be lighter
            counts["wdqs.given_up" if failed(u, exc, now=now, ms=int((clock() - t) * 1000)) else "wdqs.failed"] += 1
            continue
        settle(u, rows, now=now, ms=int((clock() - t) * 1000))
        counts["wdqs.answered"] += 1


# ── building ──

def add_linked(bq: BranchQuiz, *, now) -> bool:
    """Add the `linked` requests the branch's answered links call for. → True when there were new ones."""
    units = {u.key: u for u in QuizQuery.objects.filter(key__in=bq.keys, template="links", status=S.OK)}
    keys = list(bq.keys)
    for u in units.values():
        for text in quiz.linked_queries(list(u.rows or [])):
            k = want(L.WDQS, u.anchor, "linked", text, now=now).key
            if k not in keys:
                keys.append(k)
    if keys != bq.keys:
        bq.keys = keys
        bq.save(update_fields=["keys"])
        return True
    return False


def build(fetcher, bq: BranchQuiz, *, now, counts) -> str:
    """Build the quiz if every request has settled. → "built", "waiting", or "held" (too many query-service requests
    given up: those are asked again a day later, and the old quiz stays)."""
    if add_linked(bq, now=now):
        return "waiting"
    units = list(QuizQuery.objects.filter(key__in=bq.keys))
    if len(units) < len(set(bq.keys)) or any(u.status == S.PENDING for u in units):
        return "waiting"
    given_up = [u for u in units if u.status == S.GIVEN_UP]
    wdqs = [u for u in units if u.lane == L.WDQS]
    if wdqs and sum(u.lane == L.WDQS for u in given_up) > rules.MAX_GIVEN_UP_SHARE * len(wdqs):
        QuizQuery.objects.filter(pk__in=[u.pk for u in given_up]).update(
            status=S.PENDING, attempts=rules.MAX_ATTEMPTS - 1, next_try_at=now + timedelta(days=1))
        return "held"
    cands = []
    for u in units:
        if u.status == S.OK and u.template != "links":
            cands += quiz.parse(u.template, u.rows or [], u.anchor)
    chosen = quiz.assemble(cands, bq.anchors, bq.start, bq.end, lambda qids: wikidata.entity_labels(fetcher, qids, counts=counts))
    bq.items = quiz.save(bq.branch, chosen, now=now)
    bq.status, bq.built_at, bq.quiz_version = BranchQuiz.Status.BUILT, now, rules.QUIZ_VERSION
    bq.missing = sorted(f"{u.anchor} {u.template}: {u.last_error}"[:200] for u in given_up)
    bq.save(update_fields=["items", "status", "built_at", "quiz_version", "missing"])
    return "built"


def run(ctx, *, now, today) -> dict:
    """The completeness_quiz job: plan, read links, build. No query-service request."""
    named = ctx.opt("branches")
    named = named.split(",") if isinstance(named, str) else named
    counts = ctx.counts
    # 1. plan: named branches now; otherwise the stalest, while the query service's queue is short
    if named or backlog() < rules.QUIZ_BACKLOG:
        limit = int(ctx.opt("limit", rules.QUIZ_BRANCHES_PER_RUN))
        for b in list(stale(now=now, branches=named)[:limit]):
            if plan(b, now=now, today=today):
                counts["planned"] += 1
            if not named and backlog() >= rules.QUIZ_BACKLOG:
                break
    else:
        counts["planning_held"] += 1
    # 2. the wiki lane: links
    wiki_lane(ctx.fetcher, now=now, counts=counts, check_stop=ctx.check_stop)
    # 3. build every waiting quiz whose requests have settled
    done = {}
    for bq in BranchQuiz.objects.filter(status=BranchQuiz.Status.WAITING).select_related("branch").order_by("planned_at", "id"):
        ctx.check_stop()
        try:
            state = build(ctx.fetcher, bq, now=now, counts=counts)
        except Exception as exc:  # noqa: BLE001 — a label request that failed: it is built on the next run
            ctx.error(f"{bq.branch.slug}: {exc}")
            continue
        counts[state] += 1
        if state == "built":
            done[bq.branch.slug] = bq.items
            counts["items"] += bq.items
    # 4. forget requests no quiz has asked for in QUIZ_UNIT_KEEP_DAYS
    waiting = {k for ks in BranchQuiz.objects.filter(status=BranchQuiz.Status.WAITING).values_list("keys", flat=True) for k in ks}
    old = QuizQuery.objects.filter(wanted_at__lt=now - timedelta(days=rules.QUIZ_UNIT_KEEP_DAYS)).exclude(key__in=waiting)
    counts["requests_deleted"] += old.delete()[0]
    return done


def run_wdqs(ctx) -> None:
    """The completeness_wdqs job: one slice of the query-service lane."""
    wdqs_slice(ctx.fetcher, counts=ctx.counts, check_stop=ctx.check_stop, log=ctx.log)


def rebuild_now(fetcher, branch, *, today, log=print) -> dict:
    """Plan one branch and ask all its requests now (the gate still applies): `manage.py completeness quiz --rebuild`."""
    counts = Counter()
    now = timezone.now()
    bq = plan(branch, now=now, today=today)
    if bq is None:
        return {"state": "unmapped"}
    state = "waiting"
    for _ in range(3):  # links, then the linked requests they add, then the build
        wiki_lane(fetcher, now=now, counts=counts, keys=bq.keys)
        wdqs_slice(fetcher, counts=counts, keys=bq.keys, seconds=3600, limit=10_000, log=log)
        state = build(fetcher, bq, now=timezone.now(), counts=counts)
        if state != "waiting" or counts["wdqs.busy"] or counts["wdqs.gate_closed"]:
            break
    return {"state": state, **counts}


def status(now=None) -> dict:
    """The pipeline for the console: the gate, the requests by lane and status, the branches by state."""
    now = now or timezone.now()
    req = Counter()
    for row in QuizQuery.objects.values("lane", "status").annotate(n=Count("id")):
        req[(row["lane"], row["status"])] = row["n"]
    retrying = QuizQuery.objects.filter(status=S.PENDING, attempts__gt=0).count()
    return {
        "gate_until": wikidata.wdqs_closed_until(now),
        "requests": {lane: {st: req[(lane, st)] for st in S.values} for lane in L.values},
        "retrying": retrying,
        "branches": dict(Counter(BranchQuiz.objects.values_list("status", flat=True))),
        "missing": BranchQuiz.objects.filter(status=BranchQuiz.Status.BUILT).exclude(missing=[]).count(),
    }

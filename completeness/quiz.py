"""A quiz for each branch, built from Wikidata by fixed SPARQL templates (ADR 0051). Deterministic: the same Wikidata
answers give the same quiz. The pure part (parsing rows, choosing items, rendering questions) is separate from the
part that asks Wikidata and writes QuizItem rows, so it can be tested without a network or a database."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from . import rules

QID_RE = re.compile(r"^Q\d+$")


# ── dates ──

def year_of(value: str | None) -> float | None:
    """A Wikidata xsd:dateTime ("1944-06-06T00:00:00Z", "-0490-01-01T00:00:00Z") → a fractional year on the timeline's
    scale (negative is BCE). Wikidata's RDF years before 1 CE are off by one against the BCE number; every tolerance
    there is 25 years or more, so the difference doesn't matter."""
    if not value:
        return None
    m = re.match(r"^(-?)(\d{1,})-(\d{2})-(\d{2})", value)
    if not m:
        return None
    y = int(m.group(2)) * (-1 if m.group(1) else 1)
    month = int(m.group(3))
    return round(y + (max(1, month) - 1) / 12, 3) if month else float(y)


def fmt_year(y: float | None) -> str:
    if y is None:
        return "?"
    n = int(y) if y >= 0 else int(-y)
    return f"{n}" if y >= 0 else f"{n} BCE"


def qid_of(uri: str | None) -> str:
    q = (uri or "").rsplit("/", 1)[-1]
    return q if QID_RE.match(q) else ""


def title_of(article_uri: str | None) -> str:
    from urllib.parse import unquote

    if not article_uri or "/wiki/" not in article_uri:
        return ""
    return unquote(article_uri.split("/wiki/", 1)[1]).replace("_", " ")


# ── the SPARQL templates ──

DATES = " OPTIONAL { ?item wdt:P585 ?date } OPTIONAL { ?item wdt:P580 ?start } OPTIONAL { ?item wdt:P582 ?end } OPTIONAL { ?item wdt:P571 ?inc }"
LIFE = " OPTIONAL { ?item wdt:P569 ?born } OPTIONAL { ?item wdt:P570 ?died }"


def queries(anchor: str, start: float, end: float) -> dict[str, str]:
    """name → SPARQL for one mapped item: one property each, no UNION, no labels (fetched afterwards for the chosen
    items only, `labels_query`), each with a LIMIT. The query service times out on wider shapes."""
    b = f"wd:{anchor}"
    lo, hi = int(start) - 41, int(end) + 1
    events = " ".join(f"wd:{q}" for q in rules.EVENT_CLASSES)
    ideas = " ".join(f"wd:{q}" for q in rules.IDEA_CLASSES)
    sl = " ?item wikibase:sitelinks ?sl ."

    def office(prop):
        return (f"SELECT ?item ?sl ?start ?end ?office WHERE {{ {b} wdt:{prop} ?office . ?st ps:P39 ?office . ?item p:P39 ?st ."
                f" OPTIONAL {{ ?st pq:P580 ?start }} OPTIONAL {{ ?st pq:P582 ?end }}{sl} }} LIMIT 500")

    def held(prop):
        return (f"SELECT ?item ?sl ?start ?end WHERE {{ {b} p:{prop} ?st . ?st ps:{prop} ?item ."
                f" OPTIONAL {{ ?st pq:P580 ?start }} OPTIONAL {{ ?st pq:P582 ?end }}{sl} }} LIMIT 200")

    def ev(pattern):
        return f"SELECT DISTINCT ?item ?sl ?cls ?date ?start ?end ?inc WHERE {{ {pattern}{sl} FILTER(?sl >= {rules.MIN_SITELINKS['event']}){DATES} }} LIMIT 2000"

    def person(prop):
        floor = rules.MIN_SITELINKS["person_old" if start < rules.OLD_BEFORE else "person"]
        return (f"SELECT ?item ?sl ?born ?died WHERE {{ ?item wdt:{prop} {b} .{sl} FILTER(?sl >= {floor})"
                f" ?item wdt:P569 ?born . FILTER(YEAR(?born) >= {lo} && YEAR(?born) <= {hi}) OPTIONAL {{ ?item wdt:P570 ?died }} }} LIMIT 1000")

    signatory = (f"{{ SELECT ?item (COUNT(DISTINCT ?s) AS ?n) WHERE {{ ?item wdt:P1891 {b} . ?item wdt:P1891 ?s . }} GROUP BY ?item }}"
                 f" FILTER(?n <= {rules.MAX_SIGNATORIES}) BIND(wd:Q131569 AS ?cls)")

    return {
        "leader": office("P1906"),          # people who held the office of its head of state
        "leader_gov": office("P1313"),      # … of its head of government
        "leader_state": held("P35"),        # its head of state statements
        "leader_head": held("P6"),          # its head of government statements
        "event_significant": ev(f"{b} wdt:P793 ?item . OPTIONAL {{ ?item wdt:P31 ?cls }}"),
        "event_country": ev(f"VALUES ?cls {{ {events} }} ?item wdt:P31 ?cls . ?item wdt:P17 {b} ."),
        "event_participant": ev(f"?item wdt:P710 {b} . VALUES ?cls {{ {events} }} ?item wdt:P31 ?cls ."),
        "event_signatory": ev(signatory),   # bilateral and regional treaties only, not world conventions
        "event_period": ev(f"?item wdt:P2348 {b} . OPTIONAL {{ ?item wdt:P31 ?cls }}"),  # its time period (a dynasty, an era)
        "founder": f"SELECT ?item ?sl ?born ?died ?inc WHERE {{ VALUES ?p {{ wdt:P112 wdt:P170 }} {b} ?p ?item .{sl}{LIFE} OPTIONAL {{ ?item wdt:P571 ?inc }} }} LIMIT 50",
        "idea": f"SELECT ?item ?sl ?inc WHERE {{ VALUES ?p {{ wdt:P737 wdt:P941 }} {b} ?p ?item .{sl} OPTIONAL {{ ?item wdt:P571 ?inc }} }} LIMIT 100",
        "idea_part": f"SELECT ?item ?sl ?inc WHERE {{ ?item wdt:P361 {b} . VALUES ?ic {{ {ideas} }} ?item wdt:P31 ?ic .{sl} OPTIONAL {{ ?item wdt:P571 ?inc }} }} LIMIT 100",
        "person_citizen": person("P27"),
        "person_religion": person("P140"),
        "person_movement": person("P135"),
    }


def linked_query(qids: list[str]) -> str:
    """For the items the anchor's Wikipedia article links: the people and events among them, with dates."""
    values = " ".join(f"wd:{q}" for q in qids)
    classes = " ".join(f"wd:{q}" for q in ["Q5", *rules.EVENT_CLASSES])
    return ("SELECT ?item ?sl ?cls ?born ?died ?date ?start ?end ?inc WHERE {"
            f" VALUES ?item {{ {values} }} VALUES ?cls {{ {classes} }} ?item wdt:P31 ?cls ; wikibase:sitelinks ?sl ."
            f" FILTER(?sl >= {rules.MIN_SITELINKS['linked']}){LIFE}{DATES} }}")


def article_links(fetcher, title: str, *, counts=None) -> list[str]:
    """QIDs of the articles an English Wikipedia article links (namespace 0), in the API's order, up to MAX_LINKS:
    one MediaWiki request per 500 links (generator=links with pageprops), redirects followed."""
    from ingest import wikidata

    params = {"action": "query", "generator": "links", "titles": title, "gplnamespace": "0", "gpllimit": "max",
              "prop": "pageprops", "ppprop": "wikibase_item", "redirects": "1"}
    out = []
    while len(out) < rules.MAX_LINKS:
        data = wikidata.api_get(fetcher, params)
        if counts is not None:
            counts["mediawiki_requests"] += 1
        for page in (data.get("query") or {}).get("pages", []):
            q = (page.get("pageprops") or {}).get("wikibase_item", "")
            if QID_RE.match(q) and q not in out:
                out.append(q)
        cont = data.get("continue")
        if not cont:
            break
        params = {**params, **cont}
    return out[: rules.MAX_LINKS]


def labels_query(qids: list[str]) -> str:
    """English labels and articles for chosen items, and their offices' labels: one VALUES query."""
    values = " ".join(f"wd:{q}" for q in qids)
    return ("SELECT ?item ?label ?art WHERE {"
            f" VALUES ?item {{ {values} }}"
            ' OPTIONAL { ?item rdfs:label ?label FILTER(lang(?label) = "en") }'
            " OPTIONAL { ?art schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> } }")


# ── choosing items ──

@dataclass
class Candidate:
    qid: str
    kind: str
    label: str
    sitelinks: int
    start: float | None = None
    end: float | None = None
    enwiki: str = ""
    source: dict = field(default_factory=dict)

    def sort_key(self):
        return (-self.sitelinks, int(self.qid[1:]))


def _v(row: dict, key: str) -> str | None:
    return (row.get(key) or {}).get("value")


def _int(x) -> int:
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return 0


def parse(name: str, rows: list[dict], anchor: str) -> list[Candidate]:
    """SPARQL bindings of one template → candidates, unlabeled (`label_all` adds labels; one per row here, merged by
    `choose`)."""
    out = []
    for r in rows:
        q = qid_of(_v(r, "item"))
        if not q:
            continue
        sl = _int(_v(r, "sl"))
        src = {"query": name, "anchor": anchor}
        if name.startswith("leader"):
            office = qid_of(_v(r, "office"))
            role = {"leader_state": "head of state", "leader_head": "head of government"}.get(name, "")
            c = Candidate(q, "leader", "", sl, year_of(_v(r, "start")), year_of(_v(r, "end")), "",
                          {**src, "office": role, **({"office_qid": office} if office else {})})
        elif name.startswith("event"):
            cls = qid_of(_v(r, "cls"))
            if name != "event_significant" and cls not in rules.EVENT_CLASSES:
                continue
            if cls == "Q40231" and sl < rules.MIN_SITELINKS["election"]:
                continue
            s = year_of(_v(r, "date")) or year_of(_v(r, "start")) or year_of(_v(r, "inc"))
            c = Candidate(q, "event", "", sl, s, year_of(_v(r, "end")), "", {**src, "class": rules.EVENT_CLASSES.get(cls, "")})
        elif name in ("founder", "idea", "idea_part"):
            kind = "founder" if name == "founder" else "idea"
            s = year_of(_v(r, "born")) or year_of(_v(r, "inc"))
            c = Candidate(q, kind, "", sl, s, year_of(_v(r, "died")), "", src)
        elif name == "linked":
            if qid_of(_v(r, "cls")) == "Q5":
                c = Candidate(q, "person", "", sl, year_of(_v(r, "born")), year_of(_v(r, "died")), "", src)
            else:
                cls = qid_of(_v(r, "cls"))
                s = year_of(_v(r, "date")) or year_of(_v(r, "start")) or year_of(_v(r, "inc"))
                c = Candidate(q, "event", "", sl, s, year_of(_v(r, "end")), "", {**src, "class": rules.EVENT_CLASSES.get(cls, "")})
        elif name.startswith("person"):
            c = Candidate(q, "person", "", sl, year_of(_v(r, "born")), year_of(_v(r, "died")), "", src)
        else:
            continue
        out.append(c)
    return out


def apply_labels(chosen: list[Candidate], rows: list[dict]) -> list[Candidate]:
    """Labels and articles from `labels_query` rows; offices named by their own label. An item with no English label
    is dropped: no question a reader could answer."""
    labels, arts = {}, {}
    for r in rows:
        q = qid_of(_v(r, "item"))
        if _v(r, "label"):
            labels.setdefault(q, _v(r, "label"))
        if _v(r, "art"):
            arts.setdefault(q, title_of(_v(r, "art")))
    out = []
    for c in chosen:
        c.label = labels.get(c.qid, "")
        if not c.label or QID_RE.match(c.label):
            continue
        c.enwiki = arts.get(c.qid, "")
        if c.source.get("office_qid"):
            c.source["office"] = labels.get(c.source["office_qid"], "") or c.source.get("office", "")
        out.append(c)
    return out


def _overlaps(c: Candidate, start: float, end: float) -> bool:
    """Inside the branch's span, with the date tolerance. An undated leader, founder or idea is kept (the anchor ties
    it to the branch); an undated event or person is not (nothing to check a date against)."""
    if c.start is None:
        return c.kind in ("leader", "founder", "idea")
    tol = rules.tolerance(c.start)
    s, e = c.start, c.end if c.end is not None else c.start
    if c.kind == "person":  # alive in the span: born before its end, and not dead before its start
        return s <= end + tol and (c.end is None or c.end >= start - tol)
    return e >= start - tol and s <= end + tol


def choose(cands: list[Candidate], start: float, end: float, *, exclude: set[str] = frozenset(), slack: float = 1.0) -> list[Candidate]:
    """The quiz: candidates inside the span, one per QID (the earliest kind in KIND_ORDER wins; a leader keeps its
    first term's dates widened to its last), best known first, each kind capped. `exclude`: the branch's own anchors."""
    by_q: dict[str, Candidate] = {}
    for c in sorted(cands, key=lambda c: (rules.KIND_ORDER.index(c.kind), c.sort_key(), c.start or 0)):
        if c.qid in exclude or not _overlaps(c, start, end):
            continue
        have = by_q.get(c.qid)
        if have is None:
            by_q[c.qid] = c
        elif have.kind == c.kind == "leader" and c.start is not None:
            have.start = min(x for x in (have.start, c.start) if x is not None)
            ends = [x for x in (have.end, c.end) if x is not None]
            have.end = max(ends) if ends else None
    chosen = []
    for kind in rules.KIND_ORDER:
        cap = int(rules.KINDS[kind][0] * slack)
        chosen += sorted((c for c in by_q.values() if c.kind == kind), key=Candidate.sort_key)[:cap]
    return chosen


def question(c: Candidate, branch_name: str) -> str:
    span = fmt_year(c.start) + (f" to {fmt_year(c.end)}" if c.end is not None and c.end != c.start else "")
    if c.kind == "leader":
        office = c.source.get("office") or "head of state or government"
        return f"Who was {office} of {branch_name}" + (f", from {span}?" if c.start is not None else "?")
    if c.kind == "founder":
        return f"Who founded or created {branch_name}?"
    if c.kind == "event":
        what = c.source.get("class") or "event"
        return f"What {what} of {fmt_year(c.start)} belongs to the history of {branch_name}?"
    if c.kind == "idea":
        return f"Which idea or movement shaped {branch_name}?"
    life = f"{fmt_year(c.start)}–{fmt_year(c.end) if c.end is not None else ''}".rstrip("–")
    return f"Which figure of {branch_name}, born {life}, is among its best known?"


def span_of(branch_start: float, branch_end: float | None, today: date) -> tuple[float, float]:
    from governance.metrics import now_year

    return branch_start, branch_end if branch_end is not None else now_year(today)


# ── Wikidata and the rows ──

def anchors(branch) -> list[str]:
    from ingest.models import BranchEntity

    rows = (BranchEntity.objects.filter(branch=branch).exclude(role="member")
            .order_by("-weight", "entity__qid").values_list("entity__qid", flat=True))
    return list(dict.fromkeys(rows))[: rules.MAX_ANCHORS]


def build(fetcher, branch, *, today: date, counts=None) -> list[Candidate]:
    """Ask Wikidata for one branch's candidates and choose its quiz. Raises on a failed query (the job counts it)."""
    qs = anchors(branch)
    start, end = span_of(branch.start, branch.end, today)
    return build_for(fetcher, qs, start, end, counts=counts)


def build_for(fetcher, anchors_: list[str], start: float, end: float, *, counts=None, errors=None) -> list[Candidate]:
    """The quiz for these anchors and span: every template, twice the caps chosen, labeled, then the caps.
    `errors`: a list to collect failed templates in instead of raising."""
    from ingest import wikidata

    cands = []
    for a in anchors_:
        for name, q in queries(a, start, end).items():
            try:
                cands += parse(name, wikidata._sparql(fetcher, q), a)
            except Exception as exc:  # noqa: BLE001
                if errors is None:
                    raise
                errors.append(f"{a} {name}: {exc}")
            if counts is not None:
                counts["sparql_queries"] += 1
    for a in anchors_:  # the anchor's own Wikipedia article: who and what it links (thin Wikidata for older polities)
        try:
            arts = wikidata._sparql(fetcher, labels_query([a]))
            title = next((title_of(_v(r, "art")) for r in arts if _v(r, "art")), "")
            linked = article_links(fetcher, title, counts=counts) if title else []
            for i in range(0, len(linked), 200):
                cands += parse("linked", wikidata._sparql(fetcher, linked_query(linked[i:i + 200])), a)
                if counts is not None:
                    counts["sparql_queries"] += 1
        except Exception as exc:  # noqa: BLE001
            if errors is None:
                raise
            errors.append(f"{a} linked: {exc}")
    pre = choose(cands, start, end, exclude=set(anchors_), slack=2)
    offices = sorted({c.source["office_qid"] for c in pre if c.source.get("office_qid")})
    rows = wikidata._sparql(fetcher, labels_query([c.qid for c in pre] + offices)) if pre else []
    if counts is not None:
        counts["sparql_queries"] += 1
    return choose(apply_labels(pre, rows), start, end, exclude=set(anchors_))


def save(branch, chosen: list[Candidate], *, now) -> int:
    """Replace the branch's quiz with `chosen` (keeping the rows of items it still asks, so their results stay
    linked). → the number of items."""
    from django.db import transaction

    from .models import QuizItem

    with transaction.atomic():
        keep = {c.qid for c in chosen}
        QuizItem.objects.filter(branch=branch).exclude(qid__in=keep).delete()
        for c in chosen:
            QuizItem.objects.update_or_create(branch=branch, qid=c.qid, defaults=dict(
                kind=c.kind, label=c.label[:300], enwiki_title=c.enwiki[:300], start=c.start, end=c.end,
                sitelinks=c.sitelinks, weight=rules.weight(c.kind, c.sitelinks), question=question(c, branch.name)[:500],
                source=c.source, quiz_version=rules.QUIZ_VERSION, generated_at=now, aliases=[]))
    return len(chosen)


def stalest(limit: int, *, now, branches: list[str] | None = None):
    """Published branches with a mapped item, the ones whose quiz is oldest (or missing) first."""
    from datetime import timedelta

    from django.db.models import Exists, Max, OuterRef, Q

    from ingest.models import BranchEntity
    from timeline.models import Branch

    mapped = BranchEntity.objects.filter(branch=OuterRef("pk")).exclude(role="member")
    qs = Branch.objects.filter(Exists(mapped), status="published")
    if branches:
        return list(qs.filter(slug__in=branches).order_by("slug"))
    qs = qs.annotate(built=Max("quiz_items__generated_at"))
    due = qs.filter(Q(built__isnull=True) | Q(built__lt=now - timedelta(days=rules.QUIZ_TTL_DAYS)))
    return list(due.order_by("built", "slug")[:limit])


def run(ctx, *, now, today) -> dict:
    """The completeness_quiz job: rebuild the stalest quizzes. A branch whose query fails keeps its old quiz."""
    branches = ctx.opt("branches")
    branches = branches.split(",") if isinstance(branches, str) else branches
    limit = int(ctx.opt("limit", rules.QUIZ_BRANCHES_PER_RUN))
    done = {}
    for b in stalest(limit, now=now, branches=branches):
        ctx.check_stop()
        try:
            chosen = build(ctx.fetcher, b, today=today, counts=ctx.counts)
        except Exception as exc:  # noqa: BLE001 — one branch's failure must not stop the others
            ctx.error(f"{b.slug}: {exc}")
            continue
        done[b.slug] = save(b, chosen, now=now)
        ctx.counts["branches"] += 1
        ctx.counts["items"] += done[b.slug]
    return done

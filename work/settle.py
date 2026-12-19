"""Parked tasks settle themselves: the `settle_parked` job (docs/adr/0057-parked-tasks-settle-themselves.md).

An agent that can't do a task without a page only a person may read releases it with `needs` (ADR 0042), and the task
waits on the owner's Review page (ADR 0046). The owner wants the platform to run without that page being emptied by
hand, and no standard may drop for it: no agent reads such a page, and nothing is published or corroborated without
evidence. So the job settles the tasks nobody decided within `SETTLE_PARKED_AFTER_DAYS` of their release, always by
the conservative outcome, which writes no canonical row:

| kind | settled as | why it doesn't come straight back |
|---|---|---|
| `verify_claim` (browser or owner) | cancelled, no evidence: the claim keeps the status the evidence gives it | `held_back`: the sweep and second_source skip the claim for `RETRY_DAYS` unless something changed |
| `fill_gap` (browser) | failed: "tried, retry later" | gap_waves' `retry_after_days["failed"]` (governance/waves.py `suppressed`) |
| `write_event` (browser) | cancelled, the candidates its agent had rejected (not sourceable) | `process` clusters only open candidates |

Never settled: the owner's backlog (`payload["needs"]["backlog"]`: an explicit decision), a task anyone holds (a
person's lease from the Review page, or an agent's), a task the owner already handed back with a lead
(`payload["owner_read"]`: the owner's decision, still theirs to follow up), and every item on the Review page that
isn't a task (held drafts, pictures, rewrite edits): settling those could lose good work or change published content.

Each settled task records why in its notes (`error`, as `job:settle_parked: …`) and in `result["settled"]`; the run's
counts are its FetchRun, and the last run's summary is in JobState `settle_parked` for the digest. Nothing canonical
changes, so there is no Revision. Undo is the console's requeue (Work → kind, tab Cancelled or Failed): the task goes
back to the agents with its need cleared, as any requeue does, and its rejected candidates are opened (`reopen`).

Deterministic: the same queue and the same `now` settle the same tasks, oldest release first, at most
`SETTLE_PARKED_PER_RUN` a run. No network, no LLM.
"""

import math
from collections import Counter
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import AgentTask

S = AgentTask.Status
ACTOR = "job:settle_parked"
STATE = "settle_parked"
# The needs each kind settles from: the Review page's tasks (opsconsole.review.PERSON_NEEDS; a test holds them equal).
SETTLES = {"verify_claim": ("browser", "owner"), "fill_gap": ("browser",), "write_event": ("browser",)}
OUTCOME = {"verify_claim": S.CANCELLED, "fill_gap": S.FAILED, "write_event": S.CANCELLED}
# A settled verify_claim's claim is not queued again for this many days unless something changed (`held_back`).
RETRY_DAYS = 60
# Reasons for a verify_claim task whose work is re-reading the cited pages (the sweep's todo): one whose pages only a
# person may read, with no other readable lead, is put behind the workable ones (`person_only`).
REREAD_REASONS = ("conflict", "dead_link", "content_changed", "value_changed", "scheduled")


def after_days() -> int:
    return max(0, int(getattr(settings, "SETTLE_PARKED_AFTER_DAYS", 7)))


def per_run() -> int:
    return max(0, int(getattr(settings, "SETTLE_PARKED_PER_RUN", 100)))


def _parse(s) -> datetime | None:
    try:
        return datetime.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


def released_at(t: AgentTask) -> datetime:
    """When an agent last saw the task and released it: its need's time, else when it was made."""
    needs = (t.payload or {}).get("needs")
    return (_parse(needs.get("at")) if isinstance(needs, dict) else None) or t.created_at


def parked_at(t: AgentTask) -> datetime:
    """When the grace period began: the release, or the owner bringing it back from the backlog since."""
    needs = (t.payload or {}).get("needs")
    restored = _parse(needs.get("restored_at")) if isinstance(needs, dict) else None
    return max(released_at(t), restored) if restored else released_at(t)


def _parked_q() -> Q:
    q = Q()
    for kind, needs in SETTLES.items():
        q |= Q(kind=kind, payload__needs__kind__in=list(needs))
    backlog = Q(payload__has_key="needs") & Q(payload__needs__has_key="backlog")
    return Q(status=S.QUEUED) & q & ~backlog & ~Q(payload__has_key="owner_read")


def parked():
    """The tasks this job may settle, whatever their age: queued (nobody holds them), waiting for a person, not in the
    owner's backlog, not handed back by the owner with a lead."""
    return AgentTask.objects.filter(_parked_q())


def due(now, days: int | None = None) -> list[AgentTask]:
    """The parked tasks past the grace period, oldest release first (then id)."""
    days = after_days() if days is None else days
    if days <= 0:
        return []
    cutoff = now - timedelta(days=days)
    out = [t for t in parked() if parked_at(t) <= cutoff]
    out.sort(key=lambda t: (parked_at(t), t.pk))
    return out


# ── readable leads (verify_claim) ──

def _claim_urls(claim_id: int, suggested_by: datetime | None = None) -> list[str]:
    """The pages a verify_claim task on this claim can point an agent at: its own and its record's cited pages, and
    the lookup adapters' open suggestions (with `suggested_by`, only the ones made by then)."""
    from evidence.models import Claim, Evidence
    from ingest.models import SuggestedSource

    ids = [claim_id]
    parent = Claim.objects.filter(pk=claim_id).values_list("parent_id", flat=True).first()
    if parent:
        ids.append(parent)
    urls = list(Evidence.objects.filter(claim_id__in=ids).order_by("claim_id", "position").values_list("citation__url", flat=True))
    suggested = SuggestedSource.objects.filter(claim_id__in=ids, status=SuggestedSource.Status.SUGGESTED)
    if suggested_by is not None:
        suggested = suggested.filter(created_at__lte=suggested_by)
    urls += list(suggested.order_by("id").values_list("url", flat=True))
    return list(dict.fromkeys(u for u in urls if u))


def readable(urls) -> list[str]:
    """The URLs an agent's own script may fetch, as `GET policy` answers (agentapi/policy.py `decide`), sorted."""
    from agentapi.policy import decide

    out = []
    for u in urls:
        try:
            if u.startswith(("http://", "https://")) and decide(u)["may_fetch"]:
                out.append(u)
        except Exception:  # noqa: BLE001 — a URL the policy can't read is not a lead
            continue
    return sorted(set(out))


def readable_leads(claim_id: int, suggested_by: datetime | None = None) -> list[str]:
    return readable(_claim_urls(claim_id, suggested_by))


def held_back(claim_reasons: dict[int, str | None], now=None) -> dict[int, str]:
    """Of these claims (id → the reason a job would queue it for), the ones not to queue now: the claim's last
    verify_claim task was settled by this job fewer than RETRY_DAYS ago, the reason is the same (a None reason matches
    any: second_source's suggestions are its only lead), and no page an agent may read has appeared since (a new
    suggestion, a new citation, a publisher rated or opened up). → {id: why}"""
    if not claim_reasons:
        return {}
    now = now or timezone.now()
    since = now - timedelta(days=RETRY_DAYS)
    last = {}
    for t in (AgentTask.objects.filter(kind="verify_claim", target_claim_id__in=list(claim_reasons)).order_by("created_at", "id")
              .only("id", "status", "result", "payload", "completed_at", "target_claim_id")):
        last[t.target_claim_id] = t
    out = {}
    for cid, reason in claim_reasons.items():
        t = last.get(cid)
        mark = (t.result or {}).get("settled") if t is not None and isinstance(t.result, dict) else None
        if not isinstance(mark, dict) or t.status != S.CANCELLED or not t.completed_at or t.completed_at < since:
            continue
        if reason is not None and (t.payload or {}).get("reason", reason) != reason:
            continue  # a different problem now (a dead link, a conflict): worth another look
        if set(readable_leads(cid)) - set(mark.get("readable") or []):
            continue  # a page an agent may read appeared since
        out[cid] = f"settled {t.completed_at:%Y-%m-%d} (task #{t.pk}), no new readable lead"
    return out


def person_only(claim_id: int, reason: str) -> bool:
    """A verify_claim task whose work is re-reading its cited pages (REREAD_REASONS), when no page it points at is one
    an agent may read: every claim would end in a `needs: browser` release. Not a no_second_source task: finding a
    new source is its work, and any agent can search."""
    if reason not in REREAD_REASONS:
        return False
    urls = _claim_urls(claim_id)
    return bool(urls) and not readable(urls)


# ── the job ──

def _note(t: AgentTask, text: str) -> None:
    t.error = (t.error + "\n" if t.error else "") + f"{ACTOR}: {text}"


def settle(t: AgentTask, now, days: int, run: int | None = None) -> str | None:
    """Settle one task (inside a transaction), re-checked under its row lock. → the outcome, or None (it changed)."""
    t = AgentTask.objects.select_for_update().filter(pk=t.pk).first()
    if t is None or not AgentTask.objects.filter(_parked_q(), pk=t.pk).exists() or parked_at(t) > now - timedelta(days=days):
        return None
    needs = (t.payload or {}).get("needs") or {}
    mark = {"by": ACTOR, "at": now.isoformat(timespec="seconds"), "after_days": days, "parked_at": parked_at(t).isoformat(timespec="seconds"),
            "needs": needs.get("kind"), "by_agent": needs.get("by"), "run": run}
    outcome = OUTCOME[t.kind]
    if t.kind == "verify_claim":
        # The leads the releasing agent had. One suggested while the task was parked was offered to no agent, so it is
        # left out here and counts as new to `held_back`: the next sweep queues the claim again with it.
        mark["readable"] = readable_leads(t.target_claim_id, released_at(t)) if t.target_claim_id else []
        what = "closed without evidence: no agent may read the page it needs, and nobody read it; the claim keeps its computed status"
    elif t.kind == "fill_gap":
        what = "closed as tried: no agent may read the pages it needs; gap_waves offers the window again after its retry period"
    else:
        what = "closed as not sourceable: no agent may read the pages it needs, and nobody read them; the story's candidates the agent had are rejected"
        key = (t.payload or {}).get("cluster_key")
        if key:
            from ingest.models import Candidate

            # A candidate that joined the story while the task was parked was offered to no agent: it stays open, and
            # `process` may make a new task from it.
            mark["candidates"] = (Candidate.objects.filter(cluster_key=key, status__in=["queued", "claimed"], created_at__lte=released_at(t))
                                  .update(status="rejected", decided_by=ACTOR, decided_at=now))
    _note(t, f"settled after {days} days parked (needs {needs.get('kind')} since {mark['parked_at'][:16]}): {what}. "
             "Requeue it from the console to undo.")
    t.status, t.completed_at, t.claimed_by, t.lease_until = outcome, now, "", None
    t.result = {**(t.result if isinstance(t.result, dict) else {}), "settled": mark}
    t.save(update_fields=["status", "completed_at", "claimed_by", "lease_until", "result", "error"])
    return f"{t.kind}.{outcome}"


def reopen(t: AgentTask) -> None:
    """A requeue takes a settled task back (work.queue.requeue, in its transaction; the caller saves `t`): its
    settlement mark goes, and a write_event's candidates that this job rejected are open again."""
    if not isinstance(t.result, dict) or "settled" not in t.result:
        return
    t.result = {k: v for k, v in t.result.items() if k != "settled"} or None
    key = (t.payload or {}).get("cluster_key")
    if t.kind == "write_event" and key:
        from ingest.models import Candidate

        Candidate.objects.filter(cluster_key=key, status="rejected", decided_by=ACTOR).update(status="queued", decided_by="", decided_at=None)


def run(*, now=None, days: int | None = None, limit: int | None = None, dry_run: bool = False, run_id: int | None = None) -> dict:
    """The settle_parked job: settle the parked tasks past the grace period, oldest first, at most `limit`.
    → a summary (also kept in JobState "settle_parked" for the digest and the Review page)."""
    from ingest.models import JobState

    now = now or timezone.now()
    days = after_days() if days is None else days
    limit = per_run() if limit is None else limit
    counts = Counter()
    settled = []
    with transaction.atomic():
        if days <= 0:
            counts["off"] = 1
        else:
            todo = due(now, days)
            counts["due"] = len(todo)
            for t in todo:
                if len(settled) >= limit:
                    counts["held_by_cap"] += 1
                    continue
                out = None if dry_run else settle(t, now, days, run_id)
                if dry_run:
                    out = f"{t.kind}.{OUTCOME[t.kind]}"
                if out is None:
                    counts["changed"] += 1
                    continue
                counts[out] += 1
                settled.append(t.pk)
        counts["settled"] = len(settled)
        summary = {"at": now.isoformat(timespec="seconds"), "after_days": days, "per_run": limit, "dry_run": dry_run,
                   "counts": dict(sorted(counts.items())), "settled": settled}
        if dry_run:
            transaction.set_rollback(True)
        else:
            st, _ = JobState.objects.select_for_update().get_or_create(name=STATE, defaults={"state": {}})
            st.state = {**(st.state or {}), "last_run": summary}
            st.save(update_fields=["state", "updated_at"])
    return summary


# ── what the owner sees ──

def outlook(now=None) -> dict:
    """What settles by itself, for the Review page and the digest: the tasks waiting for a person that this job will
    close (`pending`) and within how many days at most (`days`: the youngest's grace left, stretched by the cap),
    and what it leaves for the owner. `on` is False when SETTLE_PARKED_AFTER_DAYS is 0."""
    now = now or timezone.now()
    days, cap = after_days(), per_run()
    tasks = list(parked())
    out = {"on": days > 0, "after_days": days, "per_run": cap, "pending": len(tasks), "due": 0, "days": 0}
    if not out["on"] or not tasks:
        return out
    left = [(parked_at(t) + timedelta(days=days) - now).total_seconds() / 86400 for t in tasks]
    out["due"] = sum(1 for x in left if x <= 0)
    runs = math.ceil(len(tasks) / cap) if cap else 0
    out["days"] = max(1, math.ceil(max(0.0, max(left))) + max(0, runs - 1)) if cap else 0
    if not cap:
        out["on"] = False
    return out


def digest_section() -> str:
    """For `manage.py digest`: the last run, and what settles by itself next."""
    from ingest.models import JobState

    last = (JobState.objects.filter(name=STATE).values_list("state", flat=True).first() or {}).get("last_run") or {}
    o = outlook()
    out = ["## Parked tasks (settle_parked)", ""]
    if not o["on"]:
        out.append("Off (SETTLE_PARKED_AFTER_DAYS or SETTLE_PARKED_PER_RUN is 0): parked tasks wait for the owner's Review page.")
    elif not o["pending"]:
        out.append("No task waits for a person's read.")
    else:
        out.append(f"{o['pending']} task{'s' if o['pending'] != 1 else ''} waiting for a person settle by themselves within {o['days']} days "
                   f"(after {o['after_days']} days parked, at most {o['per_run']} a run); {o['due']} are due now.")
    if last:
        c = last.get("counts") or {}
        parts = ", ".join(f"{k} {v}" for k, v in c.items() if k not in ("settled", "due") and v)
        out.append(f"Last run {last.get('at', '?')[:16]}: settled {c.get('settled', 0)} of {c.get('due', 0)} due" + (f" ({parts})" if parts else "") + ".")
    out.append("Held drafts, pictures, rewrite edits and the backlog wait for the owner; a settled task is undone with a requeue.")
    return "\n".join(out) + "\n"

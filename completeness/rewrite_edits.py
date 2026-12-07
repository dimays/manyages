"""Edits of existing events proposed by completeness rewrites (ADR 0051), and the stricter review they get.

1. A quiz `fill_gap` result may carry `edits` (`propose`): checked here (the task's branch, inside its window, no
   cite removed, every added cite readable by agents with a verbatim excerpt) and stored as `RewriteEdit` rows. Nothing
   canonical changes.
2. The round's independent reviewer decides each in the edit file (`review_ops`): an `edit` op naming `rewrite_edit`
   accepts it as proposed; a `reject` op naming it declines it (and never retracts the entry). An additive edit is
   applied by the edit file; a changing one is held for the owner's Review page (`apply_held`, as the owner).
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from . import rules
from .models import RewriteEdit
from .score import norm

FIELDS = ("title", "text", "when", "y", "end")


class Refused(ValueError):
    pass


def classify(before: dict, fields: dict) -> str:
    """additive: only `text` changes, and the old text's words all survive, in order, inside the new text (a sentence
    added; nothing removed or reworded). Anything else is changing."""
    if set(fields) - {"text"}:
        return RewriteEdit.Kind.CHANGING
    old, new = norm(before.get("text") or "").strip(), norm(fields.get("text") or "").strip()
    return RewriteEdit.Kind.ADDITIVE if old and old in new else RewriteEdit.Kind.CHANGING


def _policy(url: str) -> dict:
    from agentapi.policy import decide

    return decide(url)


def propose(task, edits: list[dict], actor: str) -> list[int]:
    """Check a quiz rewrite's edits and store them. Raises Refused naming the first problem."""
    from governance.waves import in_window
    from timeline.models import Event

    p = task.payload or {}
    if (p.get("gap") or {}).get("kind") != "quiz":
        raise Refused("edits: only a completeness rewrite task (gap.kind \"quiz\") may edit existing events")
    if len(edits) > rules.REWRITE_EDITS_MAX:
        raise Refused(f"edits: at most {rules.REWRITE_EDITS_MAX}")
    branch, win = (p.get("branch") or {}).get("id"), p.get("window") or {}
    rows = []
    for i, e in enumerate(edits):
        ev = Event.objects.select_related("branch").filter(slug=e["entry"]).first()
        if ev is None:
            raise Refused(f"edits[{i}]: no event {e['entry']!r}")
        if branch and ev.branch.slug != branch:
            raise Refused(f"edits[{i}]: {ev.slug} is on {ev.branch.slug}, not this task's branch {branch}")
        if "from" in win and not in_window({"y": ev.y, "end": ev.end}, win["from"], win["to"]):
            raise Refused(f"edits[{i}]: {ev.slug} is outside the task's window")
        if ev.status not in ("published", "review"):
            raise Refused(f"edits[{i}]: {ev.slug} is {ev.status}; only published events and drafts in review are edited")
        fields = {k: v for k, v in (e.get("fields") or {}).items() if k in FIELDS and getattr(ev, k) != v}
        if not fields and not e.get("add_cites"):
            raise Refused(f"edits[{i}]: nothing changes")
        if not e.get("add_cites"):
            raise Refused(f"edits[{i}]: every changed claim needs a new cite the agents can read (add_cites)")
        for j, c in enumerate(e["add_cites"]):
            pol = _policy(c["u"])
            if not pol.get("may_fetch"):
                raise Refused(f"edits[{i}].add_cites[{j}]: {c['u']} is not a page agents may read ({pol.get('why', pol.get('policy'))}); "
                              "a rewrite edit cites only pages the policy lets agents read")
            if not c.get("excerpt"):
                raise Refused(f"edits[{i}].add_cites[{j}]: a verbatim excerpt (at most 25 words) is required")
        before = {k: getattr(ev, k) for k in fields}
        rows.append(RewriteEdit(task=task, entry=ev.slug, branch=ev.branch.slug, fields=fields, before=before,
                                add_cites=[{**c, "method": "agent_read"} for c in e["add_cites"]], reason=e.get("reason", "")[:2000],
                                kind=classify({"text": ev.text}, fields), proposed_by=actor))
    for r in rows:
        r.save()
    return [r.pk for r in rows]


def _same(op: dict, r: RewriteEdit) -> bool:
    return dict(op.get("fields") or {}) == dict(r.fields) and list(op.get("add_cites") or []) == list(r.add_cites) and not op.get("remove_cites")


def review_ops(ops: list, actor: str) -> tuple[list, list[str], dict]:
    """Split a reviewer's edit file: ops naming `rewrite_edit` are checked against the proposal. → (the ops to apply,
    problems, {"apply": [ids], "hold": [ids], "reject": [ids]}). Additive accepted edits stay in the file (applied with
    it); changing ones and rejects leave it (held for the owner, or declined)."""
    keep, problems, plan = [], [], {"apply": [], "hold": [], "reject": []}
    for i, op in enumerate(ops):
        rid = op.get("rewrite_edit") if isinstance(op, dict) else None
        if rid is None:
            keep.append(op)
            continue
        r = RewriteEdit.objects.filter(pk=rid).first() if isinstance(rid, int) else None
        where = f"#{i} {op.get('op')} rewrite_edit {rid}"
        if r is None:
            problems.append(f"{where}: no such rewrite edit")
            continue
        if r.status != RewriteEdit.Status.PROPOSED:
            problems.append(f"{where}: it is {r.status}, not waiting for review")
            continue
        if r.proposed_by == actor:
            problems.append(f"{where}: {actor} proposed it; an independent reviewer must decide it")
            continue
        if op.get("entry") != r.entry:
            problems.append(f"{where}: it edits {r.entry}, not {op.get('entry')}")
            continue
        if op.get("op") == "reject":
            plan["reject"].append(r.pk)  # never passed on: a reject op would retract the entry
        elif op.get("op") == "edit":
            if not _same(op, r):
                problems.append(f"{where}: accept it only as proposed (the same fields and add_cites, no remove_cites); "
                                "to change it, reject it and say why")
            elif r.kind == RewriteEdit.Kind.ADDITIVE:
                keep.append({k: v for k, v in op.items() if k != "rewrite_edit"})
                plan["apply"].append(r.pk)
            else:
                plan["hold"].append(r.pk)
        else:
            problems.append(f"{where}: only an edit (accept) or a reject (decline) may name a rewrite edit")
    return keep, problems, plan


def record(plan: dict, actor: str, note: str = "") -> None:
    """After the edit file applied: mark what the reviewer decided."""
    now = timezone.now()
    for ids, status in ((plan["apply"], RewriteEdit.Status.APPLIED), (plan["hold"], RewriteEdit.Status.REVIEWED),
                        (plan["reject"], RewriteEdit.Status.REJECTED)):
        if ids:
            extra = {"decided_by": actor, "decided_at": now} if status != RewriteEdit.Status.REVIEWED else {}
            RewriteEdit.objects.filter(pk__in=ids, status=RewriteEdit.Status.PROPOSED).update(
                status=status, reviewed_by=actor, reviewed_at=now, note=note[:2000], **extra)


def apply_held(r: RewriteEdit, *, actor: str, note: str = "") -> dict:
    """The owner approves a held (changing) edit: applied through the edit-file path as `actor` (human:<user>)."""
    from timeline import edits

    if r.status != RewriteEdit.Status.REVIEWED:
        raise Refused(f"rewrite edit #{r.pk} is {r.status}")
    op = {k: v for k, v in r.op(f"rewrite edit #{r.pk} approved on the Review page" + (f": {note}" if note else "")).items() if k != "rewrite_edit"}
    out = edits.apply([op], actor=actor, source=f"review:rewrite-edit-{r.pk}")
    r.status, r.decided_by, r.decided_at, r.note = RewriteEdit.Status.APPLIED, actor, timezone.now(), (note or r.note)[:2000]
    r.save(update_fields=["status", "decided_by", "decided_at", "note"])
    return {"revisions": out.revisions}


def decline_held(r: RewriteEdit, *, actor: str, note: str = "") -> None:
    r.status, r.decided_by, r.decided_at, r.note = RewriteEdit.Status.REJECTED, actor, timezone.now(), (note or r.note)[:2000]
    r.save(update_fields=["status", "decided_by", "decided_at", "note"])


def expire(now=None) -> int:
    now = now or timezone.now()
    return RewriteEdit.objects.filter(status=RewriteEdit.Status.PROPOSED, created_at__lt=now - timedelta(days=rules.REWRITE_EDIT_EXPIRE_DAYS)).update(
        status=RewriteEdit.Status.EXPIRED, decided_by="job:completeness_rewrites", decided_at=now)

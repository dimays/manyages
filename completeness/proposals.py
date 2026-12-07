"""Missing major corpus topics as new-branch proposals (ADR 0051, refining ADR 0011): the owner reviews them like any
other proposal, as `review_branch_proposal` tasks; nothing here creates a branch. Branch governance's own `_propose`
writes the proposal and its task, so its hysteresis applies; on top of it a topic the owner rejected is never proposed
again, under this rule's key or NEW-BRANCH's."""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from django.utils import timezone

from . import rules

ACTOR = "job:completeness_score"
RULE = "CORPUS-MISSING-v1"


def key(qid: str) -> str:
    return f"CORPUS-MISSING:{qid}"


def slugify(label: str) -> str:
    t = unicodedata.normalize("NFKD", label)
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:98] or "topic"


def blocked(qids: list[str]) -> dict[str, str]:
    """qid → why it must not be proposed now: "rejected" (never again), or "open" / "decided" (already in hand)."""
    from governance.models import BranchProposal

    keys = {k: q for q in qids for k in (key(q), f"NEW-BRANCH:{q}")}
    out = {}
    for k, status in BranchProposal.objects.filter(payload__key__in=list(keys)).values_list("payload__key", "status"):
        q = keys[k]
        why = {"rejected": "rejected", "proposed": "open", "accepted": "decided", "applied": "decided"}.get(status)
        if why and out.get(q) != "rejected":
            out[q] = why
    return out


def finding(topic, mapping: dict):
    """A governance Finding for a missing topic, with NEW-BRANCH's operations (placeholders an agent fills)."""
    from governance.rules import PLACEHOLDER, Finding

    slug = slugify(topic.label)
    start = topic.start
    needs = [f"{slug}.name", f"{slug}.text", f"{slug}.cites", f"{slug}.start_when", f"{slug}.region", f"{slug}.parents"]
    if start is None:
        needs.append(f"{slug}.start")
    evidence = {
        "corpus_item": {"qid": topic.qid, "label": topic.label, "group": topic.group, "major": topic.major, "sitelinks": topic.sitelinks,
                        "start": topic.start, "end": topic.end, "wikipedia": topic.enwiki_title, "sources": topic.sources},
        "mapping": {"status": mapping.get("status"), "rule": "no branch maps it or is named for it, and no event names it in a title",
                    "detail": mapping.get("detail") or {}},
        "how_found": "The completeness evaluation's site-wide corpus (ADR 0051): a major topic of history with no branch.",
    }
    return Finding(
        rule=RULE, kind="new", branch=None, others=[], strength=round(min(3.0, topic.sitelinks / rules.MAJOR_SITELINKS), 3),
        summary=(f"{topic.label} ({topic.qid}), a major topic of the completeness corpus ({topic.group}, {topic.sitelinks} sitelinks), "
                 "has no branch. Propose a new branch, or reject it if the timeline covers it another way."),
        evidence=evidence,
        operations=[
            {"op": "create_branch", "id": slug, "fields": {"name": topic.label, "region": "global", "start": start if start is not None else PLACEHOLDER,
             "end": topic.end, "start_when": PLACEHOLDER, "end_when": None, "parents": [], "text": PLACEHOLDER, "cites": []}},
            {"op": "map_entity", "qid": topic.qid, "branch": slug, "role": topic.group},
        ],
        needs_agent=needs,
        key=key(topic.qid),
    )


def run(run, *, today: date | None = None, limit: int | None = None) -> dict:
    """Propose the heaviest missing major topics of a full run, at most PROPOSALS_PER_RUN new ones; withdraw this
    rule's open proposals whose topic is no longer missing."""
    from governance.models import BranchProposal
    from governance.review import _propose
    from work.models import AgentTask

    from .models import TopicMapping

    today = today or timezone.localdate()
    limit = rules.PROPOSALS_PER_RUN if limit is None else limit
    missing = list(TopicMapping.objects.filter(run=run, status="missing", topic__major=True).select_related("topic")
                   .order_by("-topic__sitelinks", "topic__qid"))
    why = blocked([m.topic.qid for m in missing])
    counts = {"proposed": 0, "rejected_before": 0, "in_hand": 0, "held_cap": 0, "withdrawn": 0}
    for m in missing:
        w = why.get(m.topic.qid)
        if w == "rejected":
            counts["rejected_before"] += 1
            continue
        if w:
            counts["in_hand"] += 1
            continue
        if counts["proposed"] >= limit:
            counts["held_cap"] += 1
            continue
        result = _propose(finding(m.topic, {"status": m.status, "detail": m.detail}), today, ACTOR, {})
        counts["proposed"] += result == "proposed"
    still = {key(m.topic.qid) for m in missing}
    for p in BranchProposal.objects.filter(status="proposed", created_by=ACTOR, rule_id=RULE):
        if p.payload.get("key") not in still:
            p.status, p.decided_by, p.decided_at, p.decision_note = "withdrawn", ACTOR, timezone.now(), "the topic is no longer missing"
            p.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
            AgentTask.objects.filter(target_proposal=p, status="queued").update(status="cancelled", completed_at=timezone.now())
            counts["withdrawn"] += 1
    return counts

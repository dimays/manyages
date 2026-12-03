"""The LLM judge for what a deterministic match can't settle (ADR 0051): residue items become `judge_quiz` tasks, a
batch each, under a daily cap; a verdict is a `Judgment`, reused by every later run while the candidates the judge saw
are unchanged. The judge reads only the payload (the item and its candidates' text from the snapshot) and fetches
nothing. A verdict is evaluation data: it adds nothing to the site."""

from __future__ import annotations

from django.conf import settings
from django.utils import timezone

from . import rules, score
from .models import ItemResult, Judgment, QuizItem

KIND = "judge_quiz"
ACTOR = "job:completeness_score"


def pending(run, idx: dict) -> list[dict]:
    """The run's residue items with no judgment for their current candidates, heaviest first, as payload items."""
    docs = {d.id: d for d in idx["docs"]}
    out = []
    rows = (ItemResult.objects.filter(run=run, outcome="residue").exclude(method="judged")
            .select_related("item", "item__branch").order_by("-item__weight", "item__qid"))
    for r in rows:
        i = r.item
        d = {"qid": i.qid, "label": i.label, "start": i.start, "end": i.end}
        h = score.candidates_hash(d, r.candidates, docs)
        cands = [{"id": c, "branch": docs[c].branch, "title": docs[c].title, "y": docs[c].y, "end": docs[c].end,
                  "text": docs[c].text[: rules.JUDGE_TEXT_CHARS]} for c in r.candidates if c in docs]
        if not cands:
            continue
        out.append({"item": i.pk, "branch": i.branch.slug, "question": i.question, "answer": {"label": i.label, "qid": i.qid, "kind": i.kind,
                    "start": i.start, "end": i.end, "wikipedia": i.enwiki_title}, "candidates": cands, "hash": h})
    return out


def queue(run, idx: dict, *, now=None, per_day: int | None = None) -> dict:
    """Batch the pending residue into judge_quiz tasks: JUDGE_ITEMS_PER_TASK an item, COMPLETENESS_JUDGE_TASKS_PER_DAY
    new tasks a day; items already in an open task wait for its verdict."""
    from work.models import AgentTask
    from work.queue import enqueue

    now = now or timezone.now()
    per_day = settings.COMPLETENESS_JUDGE_TASKS_PER_DAY if per_day is None else per_day
    midnight = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    room = max(0, per_day - AgentTask.objects.filter(kind=KIND, created_at__gte=midnight).count())
    waiting = {(x["item"], x["hash"]) for p in AgentTask.objects.filter(kind=KIND, status__in=("queued", "claimed")).values_list("payload", flat=True)
               for x in (p or {}).get("items", [])}
    todo = [x for x in pending(run, idx) if (x["item"], x["hash"]) not in waiting]
    made = 0
    n = rules.JUDGE_ITEMS_PER_TASK
    while todo and room > 0:
        batch, todo = todo[:n], todo[n:]
        payload = {"run": run.pk, "release": run.release_version, "items": batch,
                   "instructions": ("Skill: .claude/skills/judge-quiz. For each item, decide from its candidates' text alone whether one "
                                    "of them states the answer (the same person, event or idea, at a compatible date). Fetch nothing.")}
        enqueue(KIND, created_by=ACTOR, dedupe_key=f"judge:{run.pk}:{batch[0]['item']}", priority=5, payload=payload)
        made += 1
        room -= 1
    return {"judge_tasks": made, "judge_pending": len(todo)}


def apply(task, result: dict, actor: str) -> dict:
    """Store each verdict as a Judgment keyed by the hash the payload carried. Raises ValueError on an item or entry
    the task didn't offer."""
    offered = {x["item"]: x for x in (task.payload or {}).get("items", [])}
    stored = []
    now = timezone.now()
    for i, v in enumerate(result["verdicts"]):
        x = offered.get(v["item"])
        if x is None:
            raise ValueError(f"verdicts[{i}]: item {v['item']} is not in this task")
        entry = v.get("entry", "")
        if v["verdict"] == "covered" and entry not in {c["id"] for c in x["candidates"]}:
            raise ValueError(f"verdicts[{i}]: covered needs `entry`, one of the item's candidates")
        item = QuizItem.objects.filter(pk=v["item"]).first()
        if item is None:
            continue  # the quiz was rebuilt since: the verdict has nothing to attach to
        Judgment.objects.update_or_create(item=item, candidates_hash=x["hash"], defaults=dict(
            verdict=v["verdict"], entry=entry if v["verdict"] == "covered" else "", note=v.get("note", "")[:500], task=task,
            judged_by=actor, judged_at=now))
        stored.append({"item": v["item"], "verdict": v["verdict"]})
    return {"judged": stored}

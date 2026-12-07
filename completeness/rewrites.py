"""Targeted rewrites (ADR 0051): a window the content waves count as covered, where the branch still misses quiz items
of real weight, becomes a `fill_gap` task whose payload names the missed items. `fill_gap` is reused on purpose: its
schema, evidence packs, independent review, edit files and the Review page's `needs: browser` path all apply, so a
rewrite reaches the site only as a reviewed, cited draft. Deterministic, no LLM; the daily `completeness_rewrites`
job, after `gap_waves`."""

from __future__ import annotations

from collections import Counter

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import rules, runner

ACTOR = "job:completeness_rewrites"
PREFIX = "quiz"


def key(slug: str, ws: float, we: float) -> str:
    from governance.waves import _num

    return f"{PREFIX}:{slug}:{_num(ws)}:{_num(we)}"


def candidates(today, ctx: dict) -> list:
    """Every covered window (wave ≤ active) of a graded branch whose missed items weigh REWRITE_MIN_WEIGHT or more, as
    waves.Gap objects of kind "quiz", best first (wave, missed weight, importance)."""
    from governance import waves

    gaps, _ = waves.detect(today, context=ctx)
    is_gap = {(g.branch, g.ws, g.we) for g in gaps}
    M, imp = ctx["metrics"], ctx["importance"]
    R = waves.rules()
    ai = waves.active_index()
    missed = runner.missed_items(runner.latest_full())
    out = []
    now = waves.gm.now_year(today)
    for slug, items in missed.items():
        m = M.get(slug)
        if m is None or slug not in imp:
            continue  # exempt region, or not published
        wide = m["region"] in R["wide_regions"]
        start, end = m["start"], (m["end"] if m["end"] is not None else now)
        for wi, wave in enumerate(waves.waves()[: ai + 1]):
            for ws, we in waves.windows(wave, today, wide=wide):
                if (slug, ws, we) in is_gap or min(we, end) - max(ws, start) < R["min_overlap"] * (we - ws):
                    continue
                inside = waves.in_window_items(items, ws, we)
                weight = round(sum(i["weight"] for i in inside), 3)
                if weight < rules.REWRITE_MIN_WEIGHT:
                    continue
                g = waves.Gap(slug, wi, ws, we, "quiz", sum(1 for e in m["_event_rows"] if waves.in_window(e, ws, we)), None, "quiz")
                g.importance, g.misses = imp[slug]["score"], inside
                out.append(g)
    return sorted(out, key=lambda g: (g.wave, -sum(i["weight"] for i in g.misses), -g.importance, -g.ws, g.branch))


def payload(g, ctx: dict, refs: dict) -> dict:
    from governance import waves

    p = waves.payload(g, ctx["metrics"], ctx, refs, ctx["importance"])
    p["gap"] = {"kind": "quiz", "events_in_window": g.count, "note": "Not a gap: the window has events, but the branch's quiz finds these missing."}
    p["quiz"] = {
        "run": runner.latest_full().pk if runner.latest_full() else None,
        "missed": [waves._quiz_item(i) for i in g.misses[: rules.REWRITE_MAX_ITEMS]],
        "note": ("Leads from Wikidata (ADR 0051), never sources. Write events only for what pages you actually read support, "
                 "1–3 of the most important; report nothing_notable when none is sourceable. A missed item whose only "
                 "readable sources are browser_only: release with needs browser."),
        "edits": ("You may instead propose `edits` of the events already in the window (`in_window`), at most 3: each changed "
                  "claim cites a page GET policy lets agents read, with a verbatim excerpt; keep every existing cite and every "
                  "well-cited fact unless a source contradicts it. An independent reviewer decides each edit; one that changes "
                  "or removes existing text also waits for the owner. Nothing you propose is published by this task."),
    }
    p["instructions"] = ("Skill: .claude/skills/fill-gaps (the quiz section). This window is covered, but the branch misses the "
                         "quiz items in `quiz.missed`. Write 1–3 events for the most important of them that your own sources "
                         "support (at least one not Wikipedia), or propose edits of the window's events (`quiz.edits`), or "
                         "report that nothing notable is sourceable.")
    return p


def run(*, now=None, per_day: int | None = None, dry_run: bool = False) -> dict:
    """Queue rewrite tasks under the caps: COMPLETENESS_TASKS_PER_DAY a day (its own count), one open fill_gap per
    branch (shared with gap_waves), ADR 0026's retry rules by dedupe key. A queued rewrite whose window no longer
    qualifies is cancelled."""
    from governance import waves
    from work.models import AgentTask
    from work.queue import enqueue

    now = now or timezone.now()
    today = timezone.localtime(now).date()
    per_day = settings.COMPLETENESS_TASKS_PER_DAY if per_day is None else per_day
    counts, plan = Counter(), []
    from . import rewrite_edits

    expired = 0 if dry_run else rewrite_edits.expire(now)
    if runner.latest_full() is None:
        return {"counts": {"no_fresh_run": 1, **({"edits_expired": expired} if expired else {})}, "plan": []}
    with transaction.atomic():
        ctx = {"today": today}
        cands = candidates(today, ctx)
        keys = {key(g.branch, g.ws, g.we): g for g in cands}
        if not dry_run:
            for t in AgentTask.objects.filter(kind=waves.KIND, created_by=ACTOR, status="queued"):
                if t.dedupe_key not in keys:
                    t.status, t.completed_at = "cancelled", now
                    t.error = (t.error + "\n" if t.error else "") + f"{ACTOR}: the window no longer misses enough of the quiz"
                    t.save(update_fields=["status", "completed_at", "error"])
                    counts["cancelled"] += 1
        last = {}
        for t in AgentTask.objects.filter(kind=waves.KIND, dedupe_key__in=list(keys)).order_by("created_at", "id"):
            last[t.dedupe_key] = t
        open_by_branch = Counter(p.get("branch", {}).get("id") for p in AgentTask.objects.filter(kind=waves.KIND, status__in=waves.OPEN)
                                 .values_list("payload", flat=True))
        midnight = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
        room = max(0, per_day - AgentTask.objects.filter(kind=waves.KIND, created_by=ACTOR, created_at__gte=midnight).count())
        refs = waves.branch_refs(sorted({g.branch for g in cands}))
        R = waves.rules()
        for k, g in keys.items():
            why = waves.suppressed(last.get(k), now)
            if why:
                counts[why if why == "open" else "recent"] += 1
                continue
            if open_by_branch[g.branch] >= R["max_open_per_branch"]:
                counts["held_branch"] += 1
                continue
            if room <= 0:
                counts["held_cap"] += 1
                continue
            entry = {"branch": g.branch, "window": waves.label(g.ws, g.we), "missed": len(g.misses),
                     "weight": round(sum(i["weight"] for i in g.misses), 2), "priority": waves.priority(g)}
            if not dry_run:
                task, _ = enqueue(waves.KIND, created_by=ACTOR, dedupe_key=k, priority=waves.priority(g), payload=payload(g, ctx, refs[g.branch]),
                                  target_entry=ctx["branches"][g.branch].entry_ptr)
                entry["task"] = task.pk
            open_by_branch[g.branch] += 1
            room -= 1
            plan.append(entry)
        counts["candidates"] = len(cands)
        if expired:
            counts["edits_expired"] = expired
        counts["queued"] = len(plan)
    return {"counts": dict(counts), "plan": plan}

"""The completeness_score job (ADR 0051): grade the live release against the stored quizzes and corpus, and store the
run, its grades, item results and topic mappings. Reads the snapshot readers see, never drafts."""

from __future__ import annotations

from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from . import rules, score
from .models import BranchGrade, CorpusTopic, EvalRun, ItemResult, Judgment, QuizItem, TopicMapping


def live_content() -> tuple[str | None, dict | None]:
    from publish.release import _content_at, live_release

    version, key = live_release()
    return version, _content_at(key)


def title_qids(content: dict, fetcher=None, *, counts=None, limit: int = rules.TITLES_PER_RUN) -> dict[str, str]:
    """{title: qid} for every Wikipedia title the snapshot links: the WikiTitle cache, then (with a fetcher) up to
    `limit` unknown titles through the MediaWiki API."""
    from ingest.models import WikiTitle

    titles = score.titles_in(content)
    known = dict(WikiTitle.objects.filter(title__in=titles).values_list("title", "qid"))
    todo = sorted(t for t in titles if t not in known)[:limit]
    if fetcher is not None and todo:
        from ingest import wikidata

        known.update(wikidata.resolve_titles(fetcher, todo, counts=counts))
    return {t: q for t, q in known.items() if q}


def item_dict(i: QuizItem) -> dict:
    return {"id": i.pk, "qid": i.qid, "label": i.label, "aliases": i.aliases, "kind": i.kind, "start": i.start, "end": i.end,
            "weight": i.weight, "question": i.question, "enwiki": i.enwiki_title}


def anchors_by_branch() -> dict[str, list[tuple[str, float]]]:
    from ingest.models import BranchEntity

    out = defaultdict(list)
    for slug, qid, w in (BranchEntity.objects.exclude(role="member").order_by("branch__slug", "-weight", "entity__qid")
                         .values_list("branch__slug", "entity__qid", "weight")):
        out[slug].append((qid, w))
    return dict(out)


def relations_of(qids) -> dict[str, dict]:
    from ingest.models import Entity

    return dict(Entity.objects.filter(qid__in=list(qids)).values_list("qid", "relations"))


def grade_branches(content: dict, idx: dict, run: EvalRun, *, branches: list[str] | None = None) -> dict:
    """Answer every quiz item of the published branches in the snapshot; store results and grades."""
    published = {b["id"] for b in content.get("branches", [])}
    docs = {d.id: d for d in idx["docs"]}
    items = QuizItem.objects.select_related("branch").filter(branch__slug__in=published)
    if branches:
        items = items.filter(branch__slug__in=branches)
    by_branch = defaultdict(list)
    for i in items.order_by("branch__slug", "-weight", "qid"):
        by_branch[i.branch].append(i)
    judged = {(j.item_id, j.candidates_hash): j for j in Judgment.objects.filter(item__in=[i for v in by_branch.values() for i in v])}
    last = (EvalRun.objects.filter(scope="full", finished_at__isnull=False).exclude(pk=run.pk).order_by("-started_at").first())
    previous = dict(BranchGrade.objects.filter(run=last).values_list("branch_id", "score")) if last else {}
    results, grades, letters = [], [], defaultdict(int)
    for branch, qitems in by_branch.items():
        dicts = [item_dict(i) for i in qitems]
        answers = []
        for i, d in zip(qitems, dicts, strict=False):
            a = score.answer(d, branch.slug, idx)
            if a["outcome"] == "residue":
                j = judged.get((i.pk, score.candidates_hash(d, a["candidates"], docs)))
                if j:
                    a = {**a, "judged": j.verdict, "method": "judged", "entry": j.entry}
            answers.append(a)
            s = rules.JUDGED_SCORE[a["judged"]] if a.get("judged") else rules.OUTCOME_SCORE[a["outcome"]]
            results.append(ItemResult(run=run, item=i, outcome=a["outcome"], score=s, method=a["method"],
                                      entry=a.get("entry", "")[:120], candidates=a["candidates"]))
        g = score.grade(dicts, answers)
        grades.append(BranchGrade(run=run, branch=branch, score=g["score"], letter=g["letter"], items=g["items"],
                                  outcomes=g["outcomes"], previous_score=previous.get(branch.pk)))
        letters[g["letter"]] += 1
    ItemResult.objects.bulk_create(results, batch_size=1000)
    BranchGrade.objects.bulk_create(grades, batch_size=500)
    exempt = {b["id"] for b in content.get("branches", []) if b.get("region") in rules.EXEMPT_REGIONS}
    unmapped = sorted(published - {b.slug for b in by_branch} - exempt)
    return {"letters": dict(letters), "graded": sum(1 for g in grades if g.score is not None), "items": len(results),
            "unquizzed": len(unmapped), "unquizzed_sample": unmapped[:40]}


def map_corpus(idx: dict, run: EvalRun) -> dict:
    anchors = anchors_by_branch()
    topics = list(CorpusTopic.objects.all())
    rel = relations_of({a[0][0] for a in anchors.values() if a})
    rows, pairs = [], []
    for t in topics:
        td = {"qid": t.qid, "label": t.label, "aliases": t.aliases, "parts": t.parts, "subjects": t.subjects, "major": t.major}
        m = score.map_topic(td, anchors, idx, rel)
        rows.append(TopicMapping(run=run, topic=t, status=m["status"], branches=m["branches"], detail=m["detail"]))
        pairs.append((td, m))
    TopicMapping.objects.bulk_create(rows, batch_size=1000)
    return score.site_score(pairs)


def prune():
    keep = list(EvalRun.objects.order_by("-started_at").values_list("pk", flat=True)[: rules.KEEP_RESULT_RUNS])
    return ItemResult.objects.exclude(run__in=keep).delete()[0]


def run(*, fetcher=None, branches: list[str] | None = None, counts=None, now=None) -> EvalRun | None:
    """Grade the live release. `branches`: only those (scope "branch:<slugs>", no corpus mapping)."""
    now = now or timezone.now()
    version, content = live_content()
    if content is None:
        return None
    qmap = title_qids(content, fetcher, counts=counts)
    idx = score.index(content, qmap)
    scope = "full" if not branches else "branch:" + ",".join(sorted(branches))[:110]
    with transaction.atomic():
        r = EvalRun.objects.create(scope=scope, release_version=version or "", quiz_version=rules.QUIZ_VERSION,
                                   scoring_version=rules.SCORING_VERSION, started_at=now)
        summary = grade_branches(content, idx, r, branches=branches)
        if not branches:
            summary["site"] = map_corpus(idx, r)
            from . import proposals

            summary["proposals"] = proposals.run(r, today=timezone.localtime(now).date())
        r.summary = summary
        r.counts = {"titles": len(qmap), "items": summary["items"], "graded": summary["graded"]}
        r.finished_at = timezone.now()
        r.save(update_fields=["summary", "counts", "finished_at"])
        if not branches:
            from . import judge

            r.counts.update(judge.queue(r, idx, now=now))
            r.save(update_fields=["counts"])
    if counts is not None:
        counts.update({"items": summary["items"], "graded": summary["graded"], "pruned": prune()})
    return r


def latest_full(max_age_days: int | None = rules.GRADE_FRESH_DAYS) -> EvalRun | None:
    from datetime import timedelta

    qs = EvalRun.objects.filter(scope="full", finished_at__isnull=False)
    if max_age_days is not None:
        qs = qs.filter(finished_at__gte=timezone.now() - timedelta(days=max_age_days))
    return qs.order_by("-started_at").first()


def grades_by_slug(run: EvalRun | None) -> dict[str, float]:
    """slug → score (graded branches only) from a run: what priority reads."""
    if run is None:
        return {}
    return dict(BranchGrade.objects.filter(run=run, score__isnull=False).values_list("branch__slug", "score"))


def missed_items(run: EvalRun | None, slugs=None) -> dict[str, list[dict]]:
    """slug → the run's missed items (outcome miss, or residue judged not covered), heaviest first, as dicts."""
    if run is None:
        return {}
    qs = ItemResult.objects.filter(run=run, score=0, outcome__in=["miss", "residue"]).select_related("item", "item__branch")
    qs = qs.exclude(outcome="residue", method="")  # an unjudged residue may be covered: not a miss yet
    if slugs is not None:
        qs = qs.filter(item__branch__slug__in=list(slugs))
    out = defaultdict(list)
    for r in qs.order_by("item__branch__slug", "-item__weight", "item__qid"):
        out[r.item.branch.slug].append({**item_dict(r.item), "outcome": r.outcome})
    return dict(out)

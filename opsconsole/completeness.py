"""The Completeness page (ADR 0051): the newest grading of the live release. Reads only the completeness app's rows."""

from collections import Counter

from completeness import rules
from completeness.models import BranchGrade, EvalRun, ItemResult, QuizItem, TopicMapping

LETTERS = ["A", "B", "C", "D", "F", rules.UNGRADED]
STATUS_ORDER = ["missing", "mentioned", "split", "merged", "present"]


def latest(scope: str = "full") -> EvalRun | None:
    return EvalRun.objects.filter(scope=scope, finished_at__isnull=False).order_by("-started_at", "-id").first()


def overview(run: EvalRun | None, *, letter: str = "", status: str = "", major_only: bool = False) -> dict:
    if run is None:
        return {"run": None}
    grades = list(BranchGrade.objects.filter(run=run).select_related("branch", "branch__region").order_by("score", "branch__slug"))
    for g in grades:
        g.change = round(g.score - g.previous_score, 1) if g.score is not None and g.previous_score is not None else None
    dist = Counter(g.letter for g in grades)
    shown = [g for g in grades if not letter or g.letter == letter]
    topics = TopicMapping.objects.filter(run=run).select_related("topic")
    by_status = Counter(topics.values_list("status", flat=True))
    major_by_status = Counter(topics.filter(topic__major=True).values_list("status", flat=True))
    if status:
        topics = topics.filter(status=status)
    if major_only:
        topics = topics.filter(topic__major=True)
    topic_rows = sorted(topics, key=lambda m: (STATUS_ORDER.index(m.status), not m.topic.major, -m.topic.sitelinks, m.topic.qid))[:200]
    return {
        "run": run, "site": (run.summary or {}).get("site") or {}, "grades": shown, "graded": sum(1 for g in grades if g.score is not None),
        "dist": [(x, dist.get(x, 0)) for x in LETTERS], "dist_max": max(dist.values(), default=0) or 1,
        "unquizzed": (run.summary or {}).get("unquizzed", 0), "unquizzed_sample": (run.summary or {}).get("unquizzed_sample", []),
        "by_status": [(s, by_status.get(s, 0), major_by_status.get(s, 0)) for s in STATUS_ORDER], "topics": topic_rows,
        "letter": letter, "status": status, "major_only": major_only, "statuses": STATUS_ORDER, "letters": LETTERS,
    }


def branch_detail(slug: str) -> dict:
    g = BranchGrade.objects.filter(branch__slug=slug, run__finished_at__isnull=False).select_related("run", "branch").order_by("-run__started_at").first()
    items = list(QuizItem.objects.filter(branch__slug=slug).order_by("kind", "-weight", "qid"))
    results = {}
    if g:
        results = {r.item_id: r for r in ItemResult.objects.filter(run=g.run, item__branch__slug=slug)}
    for i in items:
        i.result = results.get(i.pk)
    history = list(BranchGrade.objects.filter(branch__slug=slug, run__scope="full").select_related("run").order_by("-run__started_at")[:12])
    topics = list(TopicMapping.objects.filter(run=g.run, branches__contains=[slug]).select_related("topic")[:40]) if g else []
    return {"grade": g, "items": items, "history": history, "topics": topics,
            "outcome_order": ["miss", "residue", "partial", "elsewhere", "hit"]}

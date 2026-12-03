"""Completeness in the order of work (ADR 0051): a graded branch's need in gap importance, missed quiz items in gap
payloads and order, and targeted rewrites as fill_gap tasks under their caps."""

from datetime import datetime, timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from completeness import rewrites, rules
from completeness.models import BranchGrade, EvalRun, ItemResult, QuizItem
from governance import waves
from publish.legacy import import_content
from timeline.models import Branch
from work.models import AgentTask

from .test_waves import RULES, TODAY, WAVES, content

NOW = timezone.make_aware(datetime(TODAY.year, TODAY.month, TODAY.day, 12))


@override_settings(CONTENT_WAVES=WAVES, GAP_RULES=RULES, COMPLETENESS_TASKS_PER_DAY=3)
class PriorityAndRewriteTests(TestCase):
    def setUp(self):
        import_content(content())
        self.alpha = Branch.objects.get(slug="alpha")
        self.run = EvalRun.objects.create(scope="full", started_at=timezone.now(), finished_at=timezone.now(), release_version="r1")
        BranchGrade.objects.create(run=self.run, branch=self.alpha, score=25.0, letter="F", items=10)

    def miss(self, qid, label, start, outcome="miss", method="", weight=1.2):
        i = QuizItem.objects.create(branch=self.alpha, kind="event", qid=qid, label=label, start=start, weight=weight, question=f"? {label}",
                                    quiz_version=rules.QUIZ_VERSION, generated_at=timezone.now())
        ItemResult.objects.create(run=self.run, item=i, outcome=outcome, score=0, method=method)
        return i

    def test_need_is_a_part_of_importance(self):
        ctx = {}
        waves.detect(TODAY, context=ctx)
        imp = ctx["importance"]
        self.assertEqual(imp["alpha"]["need"], 0.75)
        self.assertIsNone(imp["gamma"]["need"])
        with self.settings(GAP_RULES={**RULES, "completeness_need": False}):
            waves.detect(TODAY, context=(ctx2 := {}))
        self.assertIsNone(ctx2["importance"]["alpha"]["need"])
        self.assertGreater(imp["alpha"]["score"], ctx2["importance"]["alpha"]["score"])  # a poor grade lifts it

    def test_a_stale_run_is_ignored(self):
        EvalRun.objects.filter(pk=self.run.pk).update(finished_at=timezone.now() - timedelta(days=rules.GRADE_FRESH_DAYS + 1))
        ctx = {}
        waves.detect(TODAY, context=ctx)
        self.assertIsNone(ctx["importance"]["alpha"]["need"])

    def test_gap_payload_names_missed_items_in_its_window(self):
        self.miss("Q1", "Treaty of Somewhere", 1925.5)
        self.miss("Q2", "Battle of Elsewhere", 1906)
        self.miss("Q3", "Maybe covered", 1926, outcome="residue")  # not judged: not a miss yet
        out = waves.run(now=NOW, dry_run=False)
        t = AgentTask.objects.get(kind="fill_gap", payload__branch__id="alpha", payload__window__from=1920)
        self.assertEqual([m["qid"] for m in t.payload["quiz_misses"]], ["Q1"])
        self.assertTrue(out)

    def test_rewrite_for_a_covered_window(self):
        self.miss("Q2", "Battle of Elsewhere", 1906)
        self.miss("Q4", "Siege of Nowhere", 1908)
        self.miss("Q5", "Small thing", 1913, weight=0.6)  # 1910–1920 is covered, but 0.6 < REWRITE_MIN_WEIGHT
        out = rewrites.run(now=NOW)
        self.assertEqual(out["counts"]["queued"], 1, out)
        t = AgentTask.objects.get(created_by=rewrites.ACTOR)
        self.assertEqual(t.kind, "fill_gap")
        self.assertEqual(t.dedupe_key, "quiz:alpha:1900:1910")
        self.assertEqual(t.payload["gap"]["kind"], "quiz")
        self.assertEqual({m["qid"] for m in t.payload["quiz"]["missed"]}, {"Q2", "Q4"})
        self.assertEqual(t.payload["branch"]["id"], "alpha")
        self.assertEqual(t.payload["window"]["from"], 1900)
        # Run again: the task is open, so nothing new; one open fill_gap per branch holds the rest.
        again = rewrites.run(now=NOW)
        self.assertEqual(again["counts"]["queued"], 0)
        self.assertEqual(again["counts"].get("open"), 1)

    def test_caps_and_cancel(self):
        self.miss("Q2", "Battle of Elsewhere", 1906)
        self.miss("Q4", "Siege of Nowhere", 1908)
        held = rewrites.run(now=NOW, per_day=0)
        self.assertEqual(held["counts"].get("held_cap"), 1)
        self.assertFalse(AgentTask.objects.filter(created_by=rewrites.ACTOR).exists())
        rewrites.run(now=NOW)
        ItemResult.objects.filter(run=self.run).update(outcome="hit", score=1)  # the next grading finds them
        out = rewrites.run(now=NOW)
        self.assertEqual(out["counts"].get("cancelled"), 1)
        self.assertEqual(AgentTask.objects.get(created_by=rewrites.ACTOR).status, "cancelled")

    def test_no_fresh_run_no_tasks(self):
        EvalRun.objects.all().delete()
        self.assertEqual(rewrites.run(now=NOW)["counts"], {"no_fresh_run": 1})

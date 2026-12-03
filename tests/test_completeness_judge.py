"""The completeness judge (ADR 0051): residue becomes judge_quiz tasks under a cap, a verdict through the agent API's
applier becomes a Judgment, and the next grading reuses it while the candidates are unchanged."""

from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from agentapi import apply as A
from agentapi import schemas
from completeness import judge, rules, runner
from completeness.models import BranchGrade, ItemResult, Judgment, QuizItem
from timeline.models import Branch
from work.models import AgentTask

from .test_completeness_score import _branch, _event


def content(text="Sedan."):
    return {"branches": [_branch("france", "France", 987)],
            "events": [_event("fr-1870", "france", 1870.6, "Franco-Prussian War defeat", text)]}


@override_settings(COMPLETENESS_JUDGE_TASKS_PER_DAY=1)
class JudgeTests(TestCase):
    def setUp(self):
        from publish.legacy import import_content

        import_content(content())
        france = Branch.objects.get(slug="france")
        now = timezone.now()
        self.item = QuizItem.objects.create(branch=france, kind="event", qid="Q7", label="Prussian war siege", start=1870.5, weight=1.0,
                                            question="What siege …?", quiz_version=rules.QUIZ_VERSION, generated_at=now)
        for i in range(8):  # enough items to be graded
            QuizItem.objects.create(branch=france, kind="event", qid=f"Q{100 + i}", label=f"Unknown battle {i}", start=1500 + i, weight=1.0,
                                    question="?", quiz_version=rules.QUIZ_VERSION, generated_at=now)
        self.snap = mock.patch.object(runner, "live_content", return_value=("r1", content()))
        self.snap.start()
        self.addCleanup(self.snap.stop)

    def complete(self, task, verdicts):
        self.assertEqual(schemas.errors("judge_quiz", {"verdicts": verdicts}), [])
        return A.apply(task, {"verdicts": verdicts}, "agent:judge")

    def test_residue_becomes_a_task_and_a_verdict_settles_it(self):
        r1 = runner.run()
        self.assertEqual(ItemResult.objects.get(run=r1, item=self.item).outcome, "residue")
        t = AgentTask.objects.get(kind="judge_quiz")
        self.assertEqual([x["item"] for x in t.payload["items"]], [self.item.pk])
        self.assertEqual(t.payload["items"][0]["candidates"][0]["id"], "fr-1870")
        self.assertEqual(r1.counts["judge_tasks"], 1)
        self.complete(t, [{"item": self.item.pk, "verdict": "covered", "entry": "fr-1870"}])
        self.assertEqual(Judgment.objects.get(item=self.item).verdict, "covered")
        r2 = runner.run()
        res = ItemResult.objects.get(run=r2, item=self.item)
        self.assertEqual((res.outcome, res.method, res.score), ("residue", "judged", 1.0))
        self.assertEqual(BranchGrade.objects.get(run=r2).outcomes.get("judged_covered"), 1)
        self.assertEqual(AgentTask.objects.filter(kind="judge_quiz").count(), 1, "a judged item isn't asked again")

    def test_changed_candidates_are_asked_again_and_the_cap_holds(self):
        runner.run()
        t = AgentTask.objects.get(kind="judge_quiz")
        self.complete(t, [{"item": self.item.pk, "verdict": "not_covered", "note": "another siege"}])
        with mock.patch.object(runner, "live_content", return_value=("r2", content("Sedan, and a siege of Paris."))):
            r = runner.run()
        self.assertEqual(ItemResult.objects.get(run=r, item=self.item).method, "")  # the old verdict no longer applies
        self.assertEqual(r.counts["judge_tasks"], 0, "one task a day (the cap in this test)")
        self.assertEqual(r.counts["judge_pending"], 1)

    def test_an_open_task_is_not_duplicated(self):
        runner.run()
        with override_settings(COMPLETENESS_JUDGE_TASKS_PER_DAY=5):
            r = runner.run()
        self.assertEqual(r.counts["judge_tasks"], 0)
        self.assertEqual(AgentTask.objects.filter(kind="judge_quiz").count(), 1)

    def test_bad_verdicts_are_refused(self):
        runner.run()
        t = AgentTask.objects.get(kind="judge_quiz")
        with self.assertRaises(A.ApplyError):
            self.complete(t, [{"item": 999999, "verdict": "not_covered"}])
        with self.assertRaises(A.ApplyError):
            self.complete(t, [{"item": self.item.pk, "verdict": "covered", "entry": "somewhere-else"}])
        self.assertFalse(Judgment.objects.exists())
        self.assertTrue(schemas.errors("judge_quiz", {"verdicts": [{"item": 1, "verdict": "maybe"}]}))

    def test_pending_is_pure_on_the_index(self):
        r = runner.run()
        from completeness import score

        idx = score.index(content(), {})
        self.assertEqual(len(judge.pending(r, idx)), 1)

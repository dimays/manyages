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

    def test_a_task_waiting_for_a_person_does_not_hold_its_branch(self):
        """ADR 0056: a rewrite released with `needs` is parked: its window stays suppressed, but the branch is free."""
        self.miss("Q2", "Battle of Elsewhere", 1906)
        self.miss("Q4", "Siege of Nowhere", 1908)
        self.miss("Q6", "Treaty of Later", 1946, weight=2.4)  # 1940–1950 is covered too
        first = rewrites.run(now=NOW)
        self.assertEqual((first["counts"]["queued"], first["counts"].get("held_branch")), (1, 1))
        t = AgentTask.objects.get(created_by=rewrites.ACTOR)
        t.payload = {**t.payload, "needs": {"kind": "browser", "by": "agent:filler", "at": NOW.isoformat(), "reason": "jstor"}}
        t.save()
        again = rewrites.run(now=NOW)
        self.assertEqual((again["counts"]["queued"], again["counts"].get("parked"), again["counts"].get("held_branch")), (1, 1, None))
        self.assertEqual(AgentTask.objects.filter(created_by=rewrites.ACTOR, dedupe_key=t.dedupe_key).count(), 1, "no duplicate of the parked window")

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


# ── missing major topics as new-branch proposals (ADR 0051, refining ADR 0011) ──

from unittest import mock  # noqa: E402

from completeness import proposals  # noqa: E402
from completeness import rewrite_edits as RE  # noqa: E402
from completeness.models import CorpusTopic, RewriteEdit, TopicMapping  # noqa: E402
from governance.models import BranchProposal  # noqa: E402


class ProposalTests(TestCase):
    def setUp(self):
        import_content(content())
        self.run = EvalRun.objects.create(scope="full", started_at=timezone.now(), finished_at=timezone.now(), release_version="r1")
        now = timezone.now()
        for i, (qid, label, sl) in enumerate([("Q148", "People's Republic of China", 400), ("Q145", "United Kingdom", 390),
                                               ("Q869", "Thailand", 300), ("Q32", "Luxembourg", 250), ("Q1", "A minor thing", 20)]):
            t = CorpusTopic.objects.create(qid=qid, label=label, group="polity", major=sl >= 150, sitelinks=sl, start=1900 + i,
                                           corpus_version="c2", refreshed_at=now)
            TopicMapping.objects.create(run=self.run, topic=t, status="missing")

    def test_proposals_are_capped_and_reviewed_like_any_other(self):
        out = proposals.run(self.run, limit=3)
        self.assertEqual((out["proposed"], out["held_cap"]), (3, 1))  # the minor topic is never proposed
        ps = BranchProposal.objects.filter(rule_id=proposals.RULE).order_by("-evidence__corpus_item__sitelinks")
        self.assertEqual([p.payload["key"] for p in ps], ["CORPUS-MISSING:Q148", "CORPUS-MISSING:Q145", "CORPUS-MISSING:Q869"])
        p = ps[0]
        self.assertEqual((p.kind, p.branch, p.status, p.created_by), ("new", None, "proposed", proposals.ACTOR))
        self.assertEqual(p.evidence["corpus_item"]["qid"], "Q148")
        self.assertEqual([o["op"] for o in p.payload["operations"]], ["create_branch", "map_entity"])
        self.assertTrue(AgentTask.objects.filter(kind="review_branch_proposal", target_proposal=p).exists())
        from timeline.models import Branch as B

        self.assertFalse(B.objects.filter(slug="people-s-republic-of-china").exists(), "a proposal, never a branch")
        self.assertEqual(proposals.run(self.run, limit=3)["proposed"], 1, "the open ones are in hand; the fourth gets its turn")

    def test_a_rejected_topic_is_never_proposed_again(self):
        BranchProposal.objects.create(kind="new", rule_id="NEW-BRANCH-v2", payload={"key": "NEW-BRANCH:Q148"}, status="rejected",
                                      created_by="job:branches_review", decided_at=timezone.now() - timedelta(days=999))
        BranchProposal.objects.create(kind="new", rule_id=proposals.RULE, payload={"key": "CORPUS-MISSING:Q145"}, status="rejected",
                                      created_by=proposals.ACTOR, decided_at=timezone.now() - timedelta(days=999))
        out = proposals.run(self.run, limit=5)
        self.assertEqual(out["rejected_before"], 2)
        self.assertEqual(set(BranchProposal.objects.filter(status="proposed").values_list("payload__key", flat=True)),
                         {"CORPUS-MISSING:Q869", "CORPUS-MISSING:Q32"})

    def test_withdrawn_when_no_longer_missing(self):
        proposals.run(self.run, limit=1)
        TopicMapping.objects.filter(topic__qid="Q148").update(status="present")
        self.assertEqual(proposals.run(self.run, limit=0)["withdrawn"], 1)
        self.assertEqual(BranchProposal.objects.get(payload__key="CORPUS-MISSING:Q148").status, "withdrawn")


# ── rewrite edits of existing events, and their stricter review ──

def _quiz_task():
    from work.queue import enqueue

    t, _ = enqueue("fill_gap", created_by="job:completeness_rewrites", dedupe_key="quiz:alpha:1900:1910",
                   payload={"gap": {"kind": "quiz"}, "branch": {"id": "alpha"}, "window": {"from": 1900, "to": 1910}})
    return t


CITE_OK = {"t": "Alpha history", "u": "https://en.wikipedia.org/wiki/Alpha_history", "excerpt": "General Smith led the alpha army"}


@mock.patch.object(RE, "_policy", lambda url: {"may_fetch": "forbidden" not in url, "why": "test", "policy": "allowed"})
class RewriteEditTests(TestCase):
    def setUp(self):
        import_content(content())
        self.task = _quiz_task()

    def complete(self, edits, task=None):
        from agentapi import apply as A
        from agentapi import schemas

        result = {"decision": "written", "edits": edits}
        self.assertEqual(schemas.errors("fill_gap", result), [])
        return A.apply(task or self.task, result, "agent:filler")

    def add(self, entry="al-1901"):
        return {"entry": entry, "fields": {"text": "Something happened. General Smith led the alpha army."}, "add_cites": [CITE_OK],
                "reason": "Answers quiz item Q2, the general; the existing sentence and its cite stay."}

    def change(self, entry="al-1903"):
        return {"entry": entry, "fields": {"title": "Battle of Alpha"}, "add_cites": [CITE_OK], "reason": "Answers quiz item Q4 by its usual name."}

    def test_proposing_changes_nothing_and_classifies(self):
        from timeline.models import Event

        before = Event.objects.get(slug="al-1901").text
        out = self.complete([self.add(), self.change()])
        self.assertEqual(len(out["rewrite_edits"]), 2)
        self.assertEqual(Event.objects.get(slug="al-1901").text, before, "nothing canonical changes on complete")
        kinds = dict(RewriteEdit.objects.values_list("entry", "kind"))
        self.assertEqual(kinds, {"al-1901": "additive", "al-1903": "changing"})

    def test_refusals(self):
        from agentapi import apply as A

        bad = {**self.add(), "add_cites": [{**CITE_OK, "u": "https://forbidden.example/x"}]}
        with self.assertRaises(A.ApplyError):
            self.complete([bad])
        with self.assertRaises(A.ApplyError):
            self.complete([self.add(entry="be-02")])  # another branch's event
        with self.assertRaises(A.ApplyError):
            self.complete([self.add(entry="al-1912")])  # outside the window
        gap_task = AgentTask.objects.create(kind="fill_gap", created_by="job:gap_waves", payload={"gap": {"kind": "empty"}, "branch": {"id": "alpha"}})
        with self.assertRaises(A.ApplyError):
            self.complete([self.add()], task=gap_task)  # only quiz rewrites edit existing events
        self.assertFalse(RewriteEdit.objects.exists())

    def test_the_reviewer_applies_additive_holds_changing_and_declines(self):
        from timeline import edits
        from timeline.models import Event

        self.complete([self.add(), self.change(), self.add(entry="al-1905")])
        a, c, d = RewriteEdit.objects.order_by("id")
        ops = [a.op("§1: ACCEPT"), c.op("§2: ACCEPT"), {"op": "reject", "entry": d.entry, "rewrite_edit": d.pk, "reason": "§3: DECLINE"}]
        keep, problems, plan = RE.review_ops(ops, "agent:filler")
        self.assertEqual(len(problems), 3, "the proposer can't review its own edits")
        keep, problems, plan = RE.review_ops(ops, "agent:reviewer")
        self.assertEqual(problems, [])
        self.assertEqual(plan, {"apply": [a.pk], "hold": [c.pk], "reject": [d.pk]})
        self.assertEqual([op["entry"] for op in keep], ["al-1901"])
        self.assertNotIn("rewrite_edit", keep[0])
        edits.apply(keep, actor="agent:reviewer", source="test.edits.json")
        RE.record(plan, "agent:reviewer")
        self.assertIn("General Smith", Event.objects.get(slug="al-1901").text)
        self.assertEqual(Event.objects.get(slug="al-1903").title, "al 1903", "a changing edit waits for the owner")
        self.assertEqual(Event.objects.get(slug="al-1905").status, "published", "declining never retracts the event")
        self.assertEqual(dict(RewriteEdit.objects.values_list("pk", "status")), {a.pk: "applied", c.pk: "reviewed", d.pk: "rejected"})
        changed = {**c.op("x"), "fields": {"title": "Something else"}}
        self.assertTrue(RE.review_ops([changed], "agent:reviewer")[1], "accepted only as proposed (and no longer waiting)")

    def test_the_owner_decides_a_held_edit_on_the_review_page(self):
        from opsconsole import review
        from timeline.models import Event

        self.complete([self.change(), self.change(entry="al-1905")])
        c, d = RewriteEdit.objects.order_by("id")
        RE.record({"apply": [], "hold": [c.pk, d.pk], "reject": []}, "agent:reviewer")
        now = timezone.now()
        self.assertEqual(review.count(), 2)
        item = review.find(f"rewrite-{c.pk}", now)
        self.assertEqual(item.kind, "rewrite")
        self.assertEqual(review.detail(item)["changes"], [{"field": "title", "before": "al 1903", "after": "Battle of Alpha"}])
        review.decide({"item": f"rewrite-{c.pk}", "decision": "approve", "note": ""}, actor="human:owner", action_pk=1)
        self.assertEqual(Event.objects.get(slug="al-1903").title, "Battle of Alpha")
        review.decide({"item": f"rewrite-{d.pk}", "decision": "deny", "note": "keep it"}, actor="human:owner", action_pk=2)
        self.assertEqual(Event.objects.get(slug="al-1905").title, "al 1905")
        self.assertEqual(dict(RewriteEdit.objects.values_list("pk", "status")), {c.pk: "applied", d.pk: "rejected"})
        self.assertEqual(review.count(), 0)

    def test_stale_proposals_expire(self):
        self.complete([self.add()])
        RewriteEdit.objects.update(created_at=timezone.now() - timedelta(days=rules.REWRITE_EDIT_EXPIRE_DAYS + 1))
        self.assertEqual(RE.expire(), 1)
        self.assertEqual(RewriteEdit.objects.get().status, "expired")

    def test_classify(self):
        self.assertEqual(RE.classify({"text": "A happened."}, {"text": "A happened. B followed."}), "additive")
        self.assertEqual(RE.classify({"text": "A happened."}, {"text": "A occurred. B followed."}), "changing")
        self.assertEqual(RE.classify({"text": "A happened."}, {"y": 1902}), "changing")

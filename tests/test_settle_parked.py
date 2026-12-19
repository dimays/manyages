"""Parked tasks settle themselves (docs/adr/0057-parked-tasks-settle-themselves.md): each kind closes by its
conservative outcome after the grace period and writes no canonical row; the grace, the off switch and the cap; the
owner's decisions (backlog, a lead handed back, a lease) and the items that aren't tasks are left alone; the next
day's sweep and second_source don't queue the same claim again unless a readable lead appeared; a requeue undoes it;
the Review page and the digest say what settles by itself; and tasks that only a person can do go behind the rest."""

from collections import Counter
from datetime import date, timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from evidence import sweep
from evidence.models import Claim, Evidence
from governance import waves
from ingest.models import Candidate, JobState, SuggestedSource
from opsconsole import review as RV
from revisions import revising
from revisions.models import Revision
from timeline import services
from timeline.models import Entry
from work import queue, settle
from work.models import AgentTask

from .test_review import BRITANNICA, ReviewBase

READABLE = "https://www.loc.gov/item/ides-of-march/"


class SettleBase(ReviewBase):
    def park(self, kind="verify_claim", days_ago=8, **kw):
        t = self.needs_task(kind, **kw)
        at = (timezone.now() - timedelta(days=days_ago)).isoformat(timespec="seconds")
        AgentTask.objects.filter(pk=t.pk).update(payload={**t.payload, "needs": {**t.payload["needs"], "at": at}})
        t.refresh_from_db()
        return t

    def fresh(self, t):
        t.refresh_from_db()
        return t


class OutcomeTests(SettleBase):
    def test_a_verify_claim_closes_without_evidence_and_the_claim_keeps_its_status(self):
        t = self.park()
        before = (Evidence.objects.count(), Revision.objects.count(), Claim.objects.get(pk=self.date_claim.pk).status)
        out = settle.run()
        self.assertEqual(out["counts"]["verify_claim.cancelled"], 1)
        t = self.fresh(t)
        self.assertEqual(t.status, "cancelled")
        self.assertEqual(t.result["settled"]["by"], "job:settle_parked")
        self.assertIn("job:settle_parked: settled after 7 days parked", t.error)
        self.assertEqual((Evidence.objects.count(), Revision.objects.count(), Claim.objects.get(pk=self.date_claim.pk).status), before,
                         "no evidence, no canonical row, no status change")
        self.assertEqual(RV.count(), 0, "off the Review page")
        self.assertEqual(JobState.objects.get(name="settle_parked").state["last_run"]["settled"], [t.pk])

    def test_a_fill_gap_fails_so_gap_waves_retries_the_window_later(self):
        t = self.park("fill_gap", reason="https://www.un.org/x: browser_only")
        settle.run()
        t = self.fresh(t)
        self.assertEqual(t.status, "failed")
        self.assertEqual(waves.suppressed(t, timezone.now() + timedelta(days=1)), "recent_failed", "not queued again tomorrow")
        self.assertEqual(waves.suppressed(t, timezone.now() + timedelta(days=31)), "", "offered again after the retry period")

    def test_a_write_event_closes_as_not_sourceable_and_its_story_is_not_queued_again(self):
        cands = [Candidate.objects.create(title=f"story {i}", cluster_key="k-story", status=s, created_by="job:test") for i, s in enumerate(["claimed", "queued"])]
        Candidate.objects.filter(cluster_key="k-story").update(created_at=timezone.now() - timedelta(days=9))
        late = Candidate.objects.create(title="joined while it was parked", cluster_key="k-story", status="queued", created_by="job:test")
        other = Candidate.objects.create(title="another story", cluster_key="k-other", status="queued", created_by="job:test")
        t = self.park("write_event", payload={"cluster_key": "k-story", "suggested": {"title_hint": "A story"}})
        settle.run()
        t = self.fresh(t)
        self.assertEqual(t.status, "cancelled")
        self.assertEqual(t.result["settled"]["candidates"], 2)
        self.assertEqual({c.status for c in Candidate.objects.filter(pk__in=[c.pk for c in cands])}, {"rejected"})
        self.assertEqual(Candidate.objects.get(pk=cands[0].pk).decided_by, "job:settle_parked")
        self.assertEqual(Candidate.objects.get(pk=other.pk).status, "queued")
        self.assertEqual(Candidate.objects.get(pk=late.pk).status, "queued", "no agent was offered it: still open")
        from ingest.process import sync_task_states

        c = Counter()
        sync_task_states(c)
        self.assertEqual(c["candidates_requeued"], 0, "a cancelled task's candidates are not put back")
        queue.requeue([t.pk], by="human:op", reason="undo")
        self.assertEqual({(c.status, c.decided_by, c.decided_at) for c in Candidate.objects.filter(pk__in=[c.pk for c in cands])}, {("queued", "", None)},
                         "the undo opens what the job rejected")
        self.assertNotIn("settled", self.fresh(t).result or {})

    def test_a_requeue_undoes_it(self):
        t = self.park()
        settle.run()
        out = queue.requeue([t.pk], by="human:op", reason="read it after all")
        self.assertEqual(out["done"], [t.pk])
        t = self.fresh(t)
        self.assertEqual(t.status, "queued")
        self.assertNotIn("needs", t.payload)

    def test_a_settled_gap_is_a_release_in_its_rounds_record_not_a_failure(self):
        from work import rounds
        from work.models import Round

        r = Round.objects.create(started_at=timezone.now() - timedelta(days=8), status="published", trigger="manual", started_by="agent:lead")
        settled, failed = self.park("fill_gap", reason="https://www.un.org/x: browser_only"), self.needs_task("fill_gap", reason="https://www.un.org/y: browser_only")
        AgentTask.objects.filter(pk__in=[settled.pk, failed.pk]).update(round=r)
        AgentTask.objects.filter(pk=failed.pk).update(status="failed", completed_at=timezone.now())
        settle.run()
        row = rounds.progress(r)["fill_gap"]
        self.assertEqual((row["failed"], row["released"]), (1, 1))


class GraceAndCapTests(SettleBase):
    def test_the_grace_period(self):
        young = self.park(days_ago=3)
        old = self.park(days_ago=8)
        settle.run()
        self.assertEqual(self.fresh(young).status, "queued")
        self.assertEqual(self.fresh(old).status, "cancelled")
        with override_settings(SETTLE_PARKED_AFTER_DAYS=2):
            settle.run()
        self.assertEqual(self.fresh(young).status, "cancelled")

    @override_settings(SETTLE_PARKED_AFTER_DAYS=0)
    def test_zero_turns_it_off(self):
        t = self.park(days_ago=400)
        out = settle.run()
        self.assertEqual(out["counts"], {"off": 1, "settled": 0})
        self.assertEqual(self.fresh(t).status, "queued")
        self.assertFalse(settle.outlook()["on"])

    def test_the_cap_takes_the_oldest_first(self):
        a, b, c = self.park(days_ago=20), self.park(days_ago=10), self.park(days_ago=30)
        out = settle.run(limit=2)
        self.assertEqual(out["counts"]["held_by_cap"], 1)
        self.assertEqual(out["settled"], [c.pk, a.pk])
        self.assertEqual(self.fresh(b).status, "queued")

    def test_a_dry_run_writes_nothing(self):
        t = self.park()
        out = settle.run(dry_run=True)
        self.assertEqual(out["settled"], [t.pk])
        self.assertEqual(self.fresh(t).status, "queued")
        self.assertFalse(JobState.objects.filter(name="settle_parked").exists())

    def test_the_job_is_registered_daily_before_the_sweep_and_gap_waves(self):
        from ingest import job_defs, jobs  # noqa: F401 — job_defs fills the registry

        names = list(jobs.REGISTRY)
        j = jobs.REGISTRY["settle_parked"]
        self.assertEqual((j.interval, j.tags), (1440, ("maintenance",)))
        self.assertLess(names.index("settle_parked"), names.index("facts_sweep"))
        self.assertLess(names.index("settle_parked"), names.index("gap_waves"))
        self.assertLess(names.index("settle_parked"), names.index("second_source"))

    def test_it_settles_the_review_pages_tasks(self):
        self.assertEqual(settle.SETTLES, RV.PERSON_NEEDS)


class OwnerDecisionTests(SettleBase):
    def test_the_backlog_a_lead_handed_back_and_a_lease_are_left_alone(self):
        backlog = self.park()
        self.ok(self.decide("defer", f"task-{backlog.pk}"))
        lead = self.park("fill_gap", reason="https://www.un.org/x: browser_only")
        AgentTask.objects.filter(pk=lead.pk).update(payload={**lead.payload, "owner_read": {"by": "human:op", "summary": "a lead"}})
        held = self.park()
        AgentTask.objects.filter(pk=held.pk).update(status="claimed", claimed_by="human:op", lease_until=timezone.now() - timedelta(minutes=5))
        owner_we = self.park("write_event", needs="owner", reason="an owner's call")  # not the Review page's: not this job's
        out = settle.run()
        self.assertEqual(out["counts"]["settled"], 0)
        for t in (backlog, lead, owner_we):
            self.assertEqual(self.fresh(t).status, "queued")
        self.assertEqual(self.fresh(held).status, "claimed")

    def test_a_task_brought_back_from_the_backlog_gets_a_new_grace_period(self):
        t = self.park(days_ago=30)
        self.ok(self.decide("defer", f"task-{t.pk}"))
        self.ok(self.decide("restore", f"task-{t.pk}"))
        self.assertEqual(settle.run()["counts"]["settled"], 0)
        self.assertEqual(self.fresh(t).status, "queued")
        later = timezone.now() + timedelta(days=settle.after_days(), minutes=1)
        self.assertEqual(settle.run(now=later)["settled"], [t.pk])

    def test_drafts_and_needs_owner_claims(self):
        self.to_review("un-charter")
        owner = self.park(needs="owner", reason="which source is right?")
        settle.run()
        self.assertEqual(self.fresh(owner).status, "cancelled", "a verify_claim that asked the owner settles like a read: nothing written")
        self.assertEqual(Entry.objects.get(slug="un-charter").status, "review", "a held draft is left for the owner")
        self.assertEqual([i.key for i in RV.items(timezone.now())], ["draft-un-charter"])

    def test_a_decision_made_between_listing_and_settling_wins(self):
        t = self.park()
        todo = settle.due(timezone.now())
        self.ok(self.decide("defer", f"task-{t.pk}"))
        from django.db import transaction

        with transaction.atomic():
            self.assertIsNone(settle.settle(todo[0], timezone.now(), 7))
        self.assertEqual(self.fresh(t).status, "queued")


class NoRecreationTests(SettleBase):
    def stale(self, claim):
        with revising("job:test", reason="due for a recheck"):
            services.apply_changes(claim, {"status": "stale", "recheck_reason": "scheduled", "recheck_after": date.today()})

    def swept_task(self, claim):
        sweep.queue_tasks(date.today())
        t = AgentTask.objects.get(kind="verify_claim", dedupe_key=f"claim:{claim.pk}", status="queued")
        AgentTask.objects.filter(pk=t.pk).update(status="claimed", claimed_by="agent:a", lease_until=timezone.now() + timedelta(hours=1), attempts=1)
        t = queue.release(t.pk, agent="agent:a", reason=f"{BRITANNICA}: browser_only", needs="browser")
        at = (timezone.now() - timedelta(days=8)).isoformat(timespec="seconds")
        AgentTask.objects.filter(pk=t.pk).update(payload={**t.payload, "needs": {**t.payload["needs"], "at": at}})
        return t

    def test_the_next_days_sweep_leaves_it_until_a_readable_lead_appears(self):
        claim = Claim.objects.get(entry__slug="an-caesar-assassinated", field="as_written", key="")
        self.stale(claim)
        t = self.swept_task(claim)
        settle.run()
        self.assertEqual(self.fresh(t).status, "cancelled")
        stats = sweep.queue_tasks(date.today())
        self.assertEqual(stats.get("held_settled"), 1)
        self.assertFalse(AgentTask.objects.filter(kind="verify_claim", dedupe_key=f"claim:{claim.pk}", status="queued").exists(), "not recreated")
        # Something changed: a page an agent may read is suggested now.
        SuggestedSource.objects.create(claim=claim, url=READABLE, title="Ides of March", adapter="loc", created_by="job:second_source")
        with mock.patch("agentapi.policy.decide", side_effect=lambda u: {"may_fetch": u == READABLE or "wikipedia.org" in u}):
            stats = sweep.queue_tasks(date.today())
        self.assertFalse(stats.get("held_settled"))
        self.assertTrue(AgentTask.objects.filter(kind="verify_claim", dedupe_key=f"claim:{claim.pk}", status="queued").exists(), "a new lead: offered again")

    def test_a_lead_suggested_while_it_was_parked_is_offered_after_it_settles(self):
        claim = Claim.objects.get(entry__slug="an-caesar-assassinated", field="as_written", key="")
        self.stale(claim)
        t = self.swept_task(claim)
        SuggestedSource.objects.create(claim=claim, url=READABLE, title="Ides of March", adapter="loc", created_by="job:second_source")
        with mock.patch("agentapi.policy.decide", side_effect=lambda u: {"may_fetch": u == READABLE or "wikipedia.org" in u}):
            settle.run()
            self.assertEqual(self.fresh(t).status, "cancelled")
            self.assertNotIn(READABLE, self.fresh(t).result["settled"]["readable"])
            stats = sweep.queue_tasks(date.today())
        self.assertFalse(stats.get("held_settled"))
        self.assertTrue(AgentTask.objects.filter(kind="verify_claim", dedupe_key=f"claim:{claim.pk}", status="queued").exists())

    def test_a_different_reason_or_the_retry_period_offers_it_again(self):
        claim = Claim.objects.get(entry__slug="an-caesar-assassinated", field="as_written", key="")
        self.stale(claim)
        self.swept_task(claim)
        settle.run()
        self.assertTrue(settle.held_back({claim.pk: "scheduled"}))
        self.assertFalse(settle.held_back({claim.pk: "dead_link"}), "a new problem is worth another look")
        self.assertFalse(settle.held_back({claim.pk: "scheduled"}, now=timezone.now() + timedelta(days=settle.RETRY_DAYS + 1)))

    def test_second_source_holds_back_a_settled_claim(self):
        from ingest import second_source

        claim = Claim.objects.get(entry__slug="an-caesar-assassinated", field="as_written", key="")
        self.stale(claim)
        self.swept_task(claim)
        settle.run()

        class Hit:
            url, adapter, title, publisher, date, snippet, kind, ids, score = BRITANNICA + "?x", "loc", "t", "britannica.com", "", "s", "", {}, 0.5

        ctx = mock.Mock(counts=Counter(), actor="job:second_source", opt=lambda k, d=None: d)
        with mock.patch.object(second_source, "wikipedia_only_claims", return_value=[claim.pk]), \
             mock.patch.object(second_source, "claim_query", return_value=mock.Mock(title="t", year=-44)), \
             mock.patch.object(second_source.lookup, "lookup", return_value=[Hit()]):
            second_source.run_second_source(ctx)
        self.assertEqual(ctx.counts["verify_tasks_held_settled"], 1, "a person-only suggestion is no new lead")
        self.assertFalse(AgentTask.objects.filter(kind="verify_claim", dedupe_key=f"claim:{claim.pk}", status="queued").exists())


class OrderTests(SettleBase):
    def test_a_task_whose_pages_only_a_person_may_read_goes_behind(self):
        person = Claim.objects.get(entry__slug="un-charter", field="as_written", key="")  # un.org only: browser_only
        workable = Claim.objects.get(entry__slug="an-caesar-assassinated", field="as_written", key="")
        for c in (person, workable):
            with revising("job:test", reason="due"):
                services.apply_changes(c, {"status": "stale", "recheck_reason": "scheduled", "recheck_after": date.today()})
        stats = sweep.queue_tasks(date.today())
        self.assertEqual(stats["person_only"], 1)
        p = AgentTask.objects.get(dedupe_key=f"claim:{person.pk}")
        w = AgentTask.objects.get(dedupe_key=f"claim:{workable.pk}")
        self.assertEqual(p.payload["leads"], "person_only")
        self.assertNotIn("leads", w.payload)
        self.assertLess(p.priority, w.priority)
        order = list(AgentTask.objects.filter(queue.available_q(timezone.now()), kind="verify_claim").order_by("-priority", "created_at", "id")
                     .values_list("pk", flat=True))
        self.assertLess(order.index(w.pk), order.index(p.pk), "the agents' queue offers the workable one first")
        self.assertFalse(settle.person_only(person.pk, "no_second_source"), "finding a new source is an agent's work")


class OutlookTests(SettleBase):
    def test_the_review_page_and_the_digest_say_what_settles_by_itself(self):
        self.park(days_ago=1)
        self.park(days_ago=9)
        o = settle.outlook()
        self.assertEqual((o["pending"], o["due"], o["days"]), (2, 1, 6))
        r = self.page()
        self.assertContains(r, "2 items settle by themselves within 6 days")
        settle.run()
        text = settle.digest_section()
        self.assertIn("1 task waiting for a person settle by themselves within 6 days", text)
        self.assertIn("settled 1 of 1 due", text)

    def test_the_cap_stretches_the_days(self):
        for _ in range(3):
            self.park(days_ago=30)
        with override_settings(SETTLE_PARKED_PER_RUN=1):
            self.assertEqual(settle.outlook()["days"], 2, "one today, one tomorrow, one the day after")

    def test_no_line_when_nothing_waits(self):
        self.assertNotContains(self.page(), "rv-settles")

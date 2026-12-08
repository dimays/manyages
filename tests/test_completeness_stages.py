"""The quiz built in stages (ADR 0055): planning, the wiki lane, the query-service lane and its gate, building.

Every answer is a recorded shape (no network): an httpx.MockTransport routes each request by host."""

from collections import Counter
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import httpx
from django.test import TestCase
from django.utils import timezone

from completeness import quiz, rules, stages
from completeness.models import BranchQuiz, QuizItem, QuizQuery
from ingest import wikidata
from ingest.http import Fetcher
from ingest.models import BranchEntity, Entity, JobState
from publish.legacy import import_content
from timeline.models import Branch

S = QuizQuery.Status


def _branch(id, name, start, end=None, region="europe"):
    return {"id": id, "name": name, "region": region, "start": start, "end": end, "startWhen": str(start), "parents": [], "into": [],
            "text": f"{name}.", "cites": [{"t": f"{name} — Wikipedia", "u": f"https://en.wikipedia.org/wiki/{name}"}],
            **({"endWhen": str(end)} if end is not None else {})}


def b(v):
    return {"value": v}


def item(q):
    return b(f"http://www.wikidata.org/entity/{q}")


class World:
    """The three services. `sparql_status`: a status to answer every SPARQL query with (429, 504 …), or None."""

    def __init__(self):
        self.hosts = Counter()
        self.sparql_status = None
        self.fail_templates = set()  # SPARQL substrings answered 504
        self.retry_after = "120"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if path == "/robots.txt":
            return httpx.Response(404)
        self.hosts[host] += 1
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(request.url)).query).items()}
        if host == "query.wikidata.org":
            if self.sparql_status == 429:
                return httpx.Response(429, headers={"Retry-After": self.retry_after}, text="slow down")
            if self.sparql_status or any(s in q["query"] for s in self.fail_templates):
                return httpx.Response(self.sparql_status or 504, text="busy")
            return httpx.Response(200, json={"results": {"bindings": self.rows(q["query"])}})
        if host == "www.wikidata.org" and q.get("action") == "wbgetentities":
            ents = {i: {"id": i, "labels": {"en": {"value": f"Label {i}"}}, "sitelinks": {"enwiki": {"title": f"Title {i}"}}}
                    for i in q["ids"].split("|")}
            return httpx.Response(200, json={"entities": ents})
        if host == "en.wikipedia.org" and q.get("generator") == "links":
            return httpx.Response(200, json={"query": {"pages": [{"title": "Napoleon", "pageprops": {"wikibase_item": "Q517"}}]}})
        return httpx.Response(404, json={})

    def rows(self, query):
        if "wdt:P1906" in query:  # leader: the head of state's office holders
            return [{"item": item("Q2042"), "sl": b("150"), "start": b("1959-01-08T00:00:00Z"), "end": b("1969-04-28T00:00:00Z"),
                     "office": item("Q191954")}]
        if "?item wdt:P17 wd:" in query:  # event_country
            return [{"item": item("Q193"), "sl": b("90"), "cls": item("Q178561"), "date": b("1789-07-14T00:00:00Z")}]
        if "VALUES ?item" in query and "Q517" in query:  # linked
            return [{"item": item("Q517"), "sl": b("250"), "cls": item("Q5"), "born": b("1769-08-15T00:00:00Z"),
                     "died": b("1821-05-05T00:00:00Z")}]
        return []


class Ctx:
    job = "completeness_quiz"
    actor = "job:completeness_quiz"

    def __init__(self, fetcher, **opts):
        self.fetcher, self.options, self.counts, self.errors, self.lines = fetcher, opts, Counter(), [], []

    def opt(self, key, default=None):
        return self.options.get(key, default)

    def error(self, msg):
        self.errors.append(msg)

    def log(self, msg):
        self.lines.append(msg)

    def check_stop(self):
        pass


class Base(TestCase):
    def setUp(self):
        import_content({"branches": [_branch("france", "France", 987), _branch("fifth-republic", "Fifth Republic", 987),
                                     _branch("lucy", "Lucy", -3200000, -3100000, region="humans"),
                                     _branch("britain", "Britain", 1707)], "events": []})
        france = Entity.objects.create(qid="Q142", label="France")
        for slug in ("france", "fifth-republic", "lucy"):
            BranchEntity.objects.create(branch=Branch.objects.get(slug=slug), entity=france, role="polity")
        self.world = World()
        self.fetcher = Fetcher(transport=httpx.MockTransport(self.world), sleep=lambda s: None)
        self.now = timezone.now()
        self.today = self.now.date()
        self.addCleanup(wikidata._gate_here.clear)

    def ctx(self, **opts):
        return Ctx(self.fetcher, **opts)

    def assemble(self, **opts):
        ctx = self.ctx(**opts)
        stages.run(ctx, now=timezone.now(), today=self.today)
        return ctx

    def slice(self, **kw):
        counts = Counter()
        stages.wdqs_slice(self.fetcher, counts=counts, **kw)
        return counts


class Planning(Base):
    def test_a_plan_asks_every_template_and_the_links_once_and_branches_share_requests(self):
        bq = stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        n = len(quiz.queries("Q142", 987, 2026))
        self.assertEqual(len(bq.keys), n + 1)
        self.assertEqual(QuizQuery.objects.filter(lane="wdqs").count(), n)
        self.assertEqual(QuizQuery.objects.filter(lane="wiki", template="links").count(), 1)
        stages.plan(Branch.objects.get(slug="fifth-republic"), now=self.now, today=self.today)  # same anchor, same span
        self.assertEqual(QuizQuery.objects.count(), n + 1)

    def test_stale_skips_unmapped_exempt_and_waiting_branches(self):
        self.assertEqual([x.slug for x in stages.stale(now=self.now)], ["fifth-republic", "france"])
        stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        self.assertEqual([x.slug for x in stages.stale(now=self.now)], ["fifth-republic"])

    def test_a_long_queue_holds_planning(self):
        for i in range(3):
            QuizQuery.objects.create(key=f"k{i}", lane="wdqs", anchor="Q1", template="leader", text=f"q{i}", wanted_at=self.now)
        with mock.patch.object(rules, "QUIZ_BACKLOG", 3):
            ctx = self.assemble()
        self.assertEqual(ctx.counts["planning_held"], 1)
        self.assertFalse(BranchQuiz.objects.exists())

    def test_an_old_answer_is_asked_again_and_a_given_up_one_gets_its_attempts_back(self):
        u = stages.want("wdqs", "Q142", "leader", "q", now=self.now)
        stages.settle(u, [], now=self.now - timedelta(days=rules.QUIZ_TTL_DAYS + 1))
        self.assertEqual(stages.want("wdqs", "Q142", "leader", "q", now=self.now).status, S.PENDING)
        u.refresh_from_db()
        u.status, u.attempts, u.settled_at = S.GIVEN_UP, rules.MAX_ATTEMPTS, self.now - timedelta(days=rules.QUIZ_TTL_DAYS + 1)
        u.save()
        u = stages.want("wdqs", "Q142", "leader", "q", now=self.now)
        self.assertEqual((u.status, u.attempts), (S.PENDING, 0))


class Lanes(Base):
    def test_the_quiz_job_asks_the_query_service_nothing(self):
        self.assemble()
        self.assertEqual(self.world.hosts["query.wikidata.org"], 0)
        self.assertGreater(self.world.hosts["en.wikipedia.org"], 0)
        links = QuizQuery.objects.get(template="links")
        self.assertEqual((links.status, links.rows), (S.OK, ["Q517"]))

    def test_a_429_closes_the_gate_for_every_job_until_its_retry_after(self):
        stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        self.world.sparql_status = 429
        counts = self.slice()
        self.assertEqual((counts["wdqs.busy"], self.world.hosts["query.wikidata.org"]), (1, 1))
        self.assertFalse(QuizQuery.objects.filter(attempts__gt=0).exists())  # a 429 is not the request's fault
        gate = JobState.objects.get(name=wikidata.WDQS_GATE).state
        self.assertIn("429", gate["reason"])
        until = wikidata.wdqs_closed_until()
        self.assertAlmostEqual((until - timezone.now()).total_seconds(), 120, delta=5)
        self.world.sparql_status = None
        self.assertEqual(self.slice()["wdqs.gate_closed"], 1)
        with self.assertRaises(wikidata.WdqsBusy):  # any other job's query waits too
            wikidata._sparql(self.fetcher, "SELECT ?x WHERE {}")
        self.assertEqual(self.world.hosts["query.wikidata.org"], 1)
        self.assertIsNone(wikidata.wdqs_closed_until(timezone.now() + timedelta(seconds=200)))

    def test_a_retry_after_is_capped_and_a_missing_one_gets_the_default(self):
        self.world.sparql_status, self.world.retry_after = 429, "99999"
        stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        self.slice()
        self.assertLessEqual((wikidata.wdqs_closed_until() - timezone.now()).total_seconds(), wikidata.WDQS_MAX_WAIT + 1)

    def test_a_failed_request_waits_then_is_given_up(self):
        stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        self.world.fail_templates = {"wdt:P1906"}
        counts = self.slice()
        self.assertEqual(counts["wdqs.failed"], 1)
        u = QuizQuery.objects.get(template="leader")
        self.assertEqual((u.status, u.attempts), (S.PENDING, 1))
        self.assertAlmostEqual((u.next_try_at - timezone.now()).total_seconds(), 3600, delta=60)
        self.assertEqual(self.slice()["wdqs.failed"], 0)  # not due yet
        for _ in range(rules.MAX_ATTEMPTS - 1):
            QuizQuery.objects.filter(pk=u.pk).update(next_try_at=None)
            self.slice()
        u.refresh_from_db()
        self.assertEqual(u.status, S.GIVEN_UP)

    def test_a_slice_stops_when_its_time_is_spent(self):
        stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        t = iter(range(0, 10_000, 100))  # each reading of the clock is 100 s later
        counts = self.slice(clock=lambda: next(t))
        self.assertLessEqual(counts["wdqs.answered"], 2)
        self.assertTrue(QuizQuery.objects.filter(lane="wdqs", status=S.PENDING).exists())


class Building(Base):
    def finish(self):
        for _ in range(4):
            self.assemble()
            self.slice()
        self.assemble()

    def test_a_quiz_is_built_once_every_request_settled_with_labels_from_the_wikibase_api(self):
        self.assemble()
        self.assertEqual(BranchQuiz.objects.get(branch__slug="france").status, "waiting")
        self.finish()
        bq = BranchQuiz.objects.get(branch__slug="france")
        self.assertEqual((bq.status, bq.quiz_version, bq.missing), ("built", rules.QUIZ_VERSION, []))
        self.assertTrue(QuizQuery.objects.filter(template="linked", status=S.OK).exists())
        got = {i.qid: i for i in QuizItem.objects.filter(branch=bq.branch)}
        self.assertEqual(set(got), {"Q2042", "Q193", "Q517"})
        self.assertEqual((got["Q2042"].label, got["Q2042"].source["office"]), ("Label Q2042", "Label Q191954"))
        self.assertEqual(bq.items, 3)
        self.assertEqual(list(stages.stale(now=timezone.now())), [])  # fresh: not planned again

    def test_a_quiz_is_built_without_a_given_up_request_and_says_so(self):
        stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        QuizQuery.objects.filter(template="idea").update(status=S.GIVEN_UP, last_error="ReadTimeout", settled_at=self.now)
        self.finish()
        bq = BranchQuiz.objects.get(branch__slug="france")
        self.assertEqual(bq.status, "built")
        self.assertEqual(bq.missing, ["Q142 idea: ReadTimeout"])

    def test_too_many_given_up_keeps_the_old_quiz_and_asks_again_a_day_later(self):
        france = Branch.objects.get(slug="france")
        QuizItem.objects.create(branch=france, kind="event", qid="Q1", label="Old", question="?", quiz_version="q2", generated_at=self.now)
        self.assemble(branches="france")
        self.slice()
        self.assemble(branches="france")  # its links call for a linked request
        QuizQuery.objects.filter(lane="wdqs").update(status=S.GIVEN_UP, settled_at=self.now)
        ctx = self.assemble()
        self.assertEqual(ctx.counts["held"], 1)
        self.assertEqual(list(QuizItem.objects.filter(branch=france).values_list("qid", flat=True)), ["Q1"])
        u = QuizQuery.objects.filter(lane="wdqs").first()
        self.assertEqual(u.status, S.PENDING)
        self.assertGreater(u.next_try_at, timezone.now() + timedelta(hours=23))

    def test_rebuild_now_asks_one_branch_through(self):
        r = stages.rebuild_now(self.fetcher, Branch.objects.get(slug="france"), today=self.today, log=lambda m: None)
        self.assertEqual(r["state"], "built")
        self.assertEqual(QuizItem.objects.filter(branch__slug="france").count(), 3)

    def test_status_counts_the_pipeline(self):
        self.assemble()
        s = stages.status()
        self.assertEqual(s["branches"], {"waiting": 2})
        self.assertEqual(s["requests"]["wiki"]["ok"], 1)
        self.assertIsNone(s["gate_until"])


class Console(Base):
    def test_the_completeness_pages_show_the_pipeline_and_a_branch_s_build(self):
        from django.contrib.auth.models import User
        from django.urls import reverse

        self.client.force_login(User.objects.create_user("staff", password="x", is_staff=True))
        stages.plan(Branch.objects.get(slug="france"), now=self.now, today=self.today)
        r = self.client.get(reverse("opsconsole:completeness"))
        self.assertContains(r, "Quizzes being built")
        self.assertContains(r, "1 waiting on their requests")
        self.assertContains(self.client.get(reverse("opsconsole:completeness_branch", args=["france"])), "A new quiz is waiting on")
        QuizQuery.objects.filter(template="idea").update(status=S.GIVEN_UP, last_error="ReadTimeout", settled_at=self.now)
        stages.rebuild_now(self.fetcher, Branch.objects.get(slug="france"), today=self.today, log=lambda m: None)
        r = self.client.get(reverse("opsconsole:completeness_branch", args=["france"]))
        self.assertContains(r, "Quiz built")

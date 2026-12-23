"""Completeness (ADR 0051): the deterministic scorer, grades and bands, and the site-wide mapping, on a small
snapshot. Pure functions: no network, no database."""

from django.test import SimpleTestCase

from completeness import rules, score

SNAP = {
    "branches": [
        {"id": "france", "name": "France", "start": 987, "end": None, "parents": [], "text": "France since the Capetians.",
         "cites": [{"u": "https://en.wikipedia.org/wiki/France"}]},
        {"id": "vichy", "name": "Vichy France", "start": 1940, "end": 1944, "parents": ["france"], "text": "", "cites": []},
        {"id": "britain", "name": "Britain", "start": 1707, "end": None, "parents": [], "text": "", "cites": []},
    ],
    "events": [
        {"id": "fr-1789", "branch": "france", "y": 1789.5, "title": "Storming of the Bastille", "text": "The French Revolution begins.",
         "cites": [{"u": "https://en.wikipedia.org/wiki/Storming_of_the_Bastille"}]},
        {"id": "fr-1958", "branch": "france", "y": 1958.75, "title": "Fifth Republic", "text": "Charles de Gaulle drafts a new constitution."},
        {"id": "vi-1940", "branch": "vichy", "y": 1940.5, "title": "Armistice of 22 June 1940", "text": "Pétain signs."},
        {"id": "br-1815", "branch": "britain", "y": 1815.4, "title": "Battle of Waterloo", "text": "Napoleon is defeated."},
        {"id": "fr-1870", "branch": "france", "y": 1870.6, "title": "Franco-Prussian War defeat", "text": "Sedan."},
    ],
}
QIDS = {"France": "Q142", "Storming of the Bastille": "Q193"}


def item(qid, label, kind="event", start=None, end=None, weight=1.0):
    return {"qid": qid, "label": label, "kind": kind, "start": start, "end": end, "weight": weight, "aliases": []}


class Scoring(SimpleTestCase):
    def setUp(self):
        self.idx = score.index(SNAP, QIDS)

    def test_hit_by_qid(self):
        r = score.answer(item("Q193", "Storming of the Bastille", start=1789.5), "france", self.idx)
        self.assertEqual((r["outcome"], r["method"], r["entry"]), ("hit", "qid", "fr-1789"))

    def test_hit_by_label_and_subtree(self):
        r = score.answer(item("Q2042", "Charles de Gaulle", "leader", 1959, 1969), "france", self.idx)
        self.assertEqual((r["outcome"], r["method"]), ("hit", "label"))
        r = score.answer(item("Q5", "Armistice of 22 June 1940", start=1940.5), "france", self.idx)
        self.assertEqual(r["entry"], "vi-1940")  # a child branch's event counts for its parent

    def test_date_outside_tolerance_is_not_a_hit(self):
        r = score.answer(item("Q6", "Storming of the Bastille", start=1689), "france", self.idx)
        self.assertNotEqual(r["outcome"], "hit")

    def test_elsewhere(self):
        r = score.answer(item("Q48314", "Battle of Waterloo", start=1815.4), "france", self.idx)
        self.assertEqual((r["outcome"], r["branch"]), ("elsewhere", "britain"))

    def test_partial_residue_miss(self):
        r = score.answer(item("Q46083", "Prussian war defeat at Sedan", start=1870.5), "france", self.idx)
        self.assertEqual(r["outcome"], "partial")
        r = score.answer(item("Q7", "Prussian war siege", start=1870.5), "france", self.idx)
        self.assertEqual(r["outcome"], "residue")
        self.assertEqual(r["candidates"], ["fr-1870"])
        r = score.answer(item("Q8", "Edict of Nantes", start=1598), "france", self.idx)
        self.assertEqual(r["outcome"], "miss")

    def test_grade_and_bands(self):
        items = [item(f"Q{i}", "x", weight=1.0) for i in range(10)]
        res = [{"outcome": "hit"}] * 7 + [{"outcome": "elsewhere"}] + [{"outcome": "residue", "judged": "covered"}] + [{"outcome": "miss"}]
        g = score.grade(items, res)
        self.assertEqual(g["score"], 85.0)
        self.assertEqual(g["letter"], "B")  # the owner's bands: A >= 90, B >= 80
        self.assertEqual(g["outcomes"]["judged_covered"], 1)
        self.assertEqual(score.grade(items[:3], res[:3])["letter"], rules.UNGRADED)
        self.assertEqual(rules.letter(59.9, 10), "F")
        self.assertEqual(rules.letter(90, 10), "A")

    def test_candidates_hash_changes_with_text(self):
        docs = {d.id: d for d in self.idx["docs"]}
        h1 = score.candidates_hash(item("Q7", "x"), ["fr-1870"], docs)
        docs["fr-1870"].text = "changed"
        self.assertNotEqual(h1, score.candidates_hash(item("Q7", "x"), ["fr-1870"], docs))


class SiteMapping(SimpleTestCase):
    def setUp(self):
        self.idx = score.index(SNAP, QIDS)
        self.anchors = {"france": [("Q142", 1.0)], "vichy": [("Q69461", 1.0), ("Q999", 0.5)], "britain": [("Q174193", 1.0)]}

    def m(self, qid, label, **kw):
        return score.map_topic({"qid": qid, "label": label, **kw}, self.anchors, self.idx, {"Q69461": {"P361": ["Q71084"]}})

    def test_statuses(self):
        self.assertEqual(self.m("Q142", "France")["status"], "present")
        self.assertEqual(self.m("Q999", "Something")["status"], "merged")
        split = self.m("Q71084", "Modern France", parts=["Q174193"])
        self.assertEqual((split["status"], split["branches"]), ("split", ["britain", "vichy"]))
        self.assertEqual(self.m("Q48314", "Battle of Waterloo")["status"], "mentioned")
        self.assertEqual(self.m("Q1", "Edict of Nantes")["status"], "missing")

    def test_a_branch_named_for_the_topic_is_present(self):
        anchors = {**self.anchors, "france": [("Q999999", 1.0), ("Q142", 0.4)]}  # France mapped below another item
        m = score.map_topic({"qid": "Q142", "label": "France"}, anchors, self.idx, {})
        self.assertEqual((m["status"], m["branches"]), ("present", ["france"]))
        snap = {**SNAP, "branches": SNAP["branches"] + [{"id": "germany", "name": "Germany (reunified)", "start": 1990, "parents": [], "text": "", "cites": []}]}
        m = score.map_topic({"qid": "Q183", "label": "Germany"}, {"germany": [("Q1", 1.0), ("Q183", 0.5)]}, score.index(snap, QIDS), {})
        self.assertEqual((m["status"], m["branches"]), ("present", ["germany"]), "a qualifier in parentheses doesn't hide the name")
        m = score.map_topic({"qid": "Q174193", "label": "Britain"}, {}, self.idx, {})  # not mapped at all
        self.assertEqual((m["status"], m["detail"]["rule"]), ("present", "a branch named for it, not mapped"))

    def test_site_score(self):
        s = score.site_score([({"major": True}, {"status": "present"}), ({"major": False}, {"status": "missing"})])
        self.assertAlmostEqual(s["score"], 66.7)
        self.assertEqual(s["by_status"], {"present": 1, "missing": 1})


# ── with a database: the run, its rows, and the console ──

from unittest import mock  # noqa: E402

from django.contrib.auth.models import User  # noqa: E402
from django.test import TestCase  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from completeness import runner  # noqa: E402
from completeness.models import (  # noqa: E402
    BranchGrade,
    CorpusTopic,
    EvalRun,
    ItemResult,
    QuizItem,
    TopicMapping,
)


def _cite(t):
    return {"t": f"{t} — Wikipedia", "u": f"https://en.wikipedia.org/wiki/{t.replace(' ', '_')}"}


def _branch(id, name, start, end=None, parents=()):
    b = {"id": id, "name": name, "region": "europe", "start": start, "end": end, "startWhen": str(start), "parents": list(parents),
         "into": [], "text": f"{name}.", "cites": [_cite(name)]}
    if end is not None:
        b["endWhen"] = str(end)
    return b


def _event(id, br, y, title, text="Something happened."):
    return {"id": id, "branch": br, "y": y, "when": str(int(y)), "title": title, "text": text, "imp": 2, "cites": [_cite(title)]}


def db_content():
    return {"branches": [_branch("france", "France", 987), _branch("britain", "Britain", 1707)],
            "events": [_event("fr-1789", "france", 1789.5, "Storming of the Bastille"),
                       _event("fr-1958", "france", 1958.75, "Fifth Republic", "Charles de Gaulle drafts a new constitution."),
                       _event("br-1815", "britain", 1815.4, "Battle of Waterloo")]}


class RunTests(TestCase):
    def setUp(self):
        from ingest.models import BranchEntity, Entity
        from publish.legacy import import_content
        from timeline.models import Branch

        import_content(db_content())
        self.france = Branch.objects.get(slug="france")
        now = timezone.now()
        items = [("Q193", "Storming of the Bastille", "event", 1789.5), ("Q2042", "Charles de Gaulle", "leader", 1959),
                 ("Q48314", "Battle of Waterloo", "event", 1815.4), ("Q8", "Edict of Nantes", "event", 1598)]
        items += [(f"Q{900 + i}", f"Unknown battle {i}", "event", 1700 + i) for i in range(6)]
        for q, label, kind, start in items:
            QuizItem.objects.create(branch=self.france, kind=kind, qid=q, label=label, start=start, weight=1.0, question=f"? {label}",
                                    quiz_version=rules.QUIZ_VERSION, generated_at=now)
        for qid, b in (("Q142", "france"), ("Q174193", "britain")):
            e = Entity.objects.create(qid=qid, label=qid)
            BranchEntity.objects.create(branch=Branch.objects.get(slug=b), entity=e, role="polity")
        for qid, label, major in (("Q142", "France", True), ("Q1", "Edict of Nantes", False)):
            CorpusTopic.objects.create(qid=qid, label=label, group="polity", major=major, corpus_version="c1", refreshed_at=now)
        self.patch = mock.patch.object(runner, "live_content", return_value=("2026.12.01.1", db_content()))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_run_stores_grades_results_and_mappings(self):
        r = runner.run()
        self.assertEqual((r.scope, r.release_version), ("full", "2026.12.01.1"))
        g = BranchGrade.objects.get(run=r, branch=self.france)
        self.assertEqual(g.items, 10)
        # 2 hits (Bastille by label, de Gaulle by label), 1 elsewhere (Waterloo): (2 + 0.5) / 10
        self.assertEqual(g.score, 25.0)
        self.assertEqual(g.letter, "F")
        self.assertEqual(ItemResult.objects.filter(run=r).count(), 10)
        self.assertEqual(ItemResult.objects.get(run=r, item__qid="Q48314").outcome, "elsewhere")
        self.assertEqual(dict(TopicMapping.objects.filter(run=r).values_list("topic__qid", "status")), {"Q142": "present", "Q1": "missing"})
        self.assertEqual(r.summary["site"]["by_status"], {"present": 1, "missing": 1})
        self.assertIn("britain", r.summary["unquizzed_sample"])
        self.assertEqual(runner.grades_by_slug(runner.latest_full()), {"france": 25.0})

    def test_a_second_run_records_the_change_and_branch_scope_skips_the_corpus(self):
        first = runner.run()
        second = runner.run(branches=["france"])
        self.assertEqual(second.scope, "branch:france")
        self.assertFalse(TopicMapping.objects.filter(run=second).exists())
        third = runner.run()
        self.assertEqual(BranchGrade.objects.get(run=third, branch=self.france).previous_score, 25.0)
        self.assertEqual(runner.latest_full(), third)
        self.assertNotEqual(first.pk, third.pk)

    def test_no_release_no_run(self):
        with mock.patch.object(runner, "live_content", return_value=(None, None)):
            self.assertIsNone(runner.run())
        self.assertFalse(EvalRun.objects.exists())

    def test_console_pages(self):
        staff = User.objects.create_user("staff", password="x", is_staff=True)
        self.client.force_login(staff)
        r = self.client.get(reverse("opsconsole:completeness"))
        self.assertContains(r, "No grading yet")
        runner.run()
        r = self.client.get(reverse("opsconsole:completeness"))
        self.assertContains(r, "France")
        self.assertContains(r, "Edict of Nantes")
        self.assertContains(self.client.get(reverse("opsconsole:completeness") + "?status=missing&major=1"), "Corpus mapping")
        r = self.client.get(reverse("opsconsole:completeness_branch", args=["france"]))
        self.assertContains(r, "Charles de Gaulle")
        self.assertContains(r, "elsewhere")
        self.assertEqual(self.client.get(reverse("opsconsole:completeness_branch", args=["nowhere"])).status_code, 404)

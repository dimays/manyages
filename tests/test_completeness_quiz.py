"""Completeness (ADR 0051): the quiz's parsing and choice, and the corpus's parsing. Pure functions: no network, no
database."""

from django.test import SimpleTestCase

from completeness import corpus, quiz, rules


def b(v):
    return {"value": v}


def row(qid, label, sl, **kw):
    r = {"item": b(f"http://www.wikidata.org/entity/{qid}"), "label": b(label), "sl": b(str(sl))}
    for k, v in kw.items():
        r[k] = b(v)
    return r


class Dates(SimpleTestCase):
    def test_year_of(self):
        self.assertEqual(quiz.year_of("1944-06-06T00:00:00Z"), round(1944 + 5 / 12, 3))
        self.assertEqual(quiz.year_of("-0490-01-01T00:00:00Z"), -490)
        self.assertIsNone(quiz.year_of(None))
        self.assertIsNone(quiz.year_of("garbage"))

    def test_tolerance_widens_with_age(self):
        self.assertLess(rules.tolerance(1950), rules.tolerance(1600))
        self.assertLess(rules.tolerance(1600), rules.tolerance(800))
        self.assertLess(rules.tolerance(-500), rules.tolerance(-3000))


class Choosing(SimpleTestCase):
    def test_parse_label_and_choose(self):
        rows = [row("Q2042", "", 200, start="1959-01-08T00:00:00Z", end="1969-04-28T00:00:00Z", office="http://www.wikidata.org/entity/Q191954"),
                row("Q2042", "", 200, start="1944-06-03T00:00:00Z", end="1946-01-20T00:00:00Z", office="http://www.wikidata.org/entity/Q191954"),
                row("Q999", "", 5)]
        cands = quiz.parse("leader", rows, "Q142")
        self.assertEqual(len(cands), 3)
        pre = quiz.choose(cands, 987, 2026.9, slack=2)
        self.assertEqual(len(pre), 2)  # Q2042 once, its terms merged
        labels = [row("Q2042", "Charles de Gaulle", 0, art="https://en.wikipedia.org/wiki/Charles_de_Gaulle"),
                  row("Q191954", "President of France", 0)]
        chosen = quiz.apply_labels(pre, labels)
        self.assertEqual([c.qid for c in chosen], ["Q2042"])  # Q999 has no English label: dropped
        self.assertEqual(chosen[0].start, round(1944 + 5 / 12, 3))  # first term to last
        self.assertEqual(chosen[0].enwiki, "Charles de Gaulle")
        self.assertIn("President of France", quiz.question(chosen[0], "France"))

    def test_span_and_caps(self):
        events = [row(f"Q{i}", "", 100 - i, date=f"{1500 + i}-01-01T00:00:00Z", cls="http://www.wikidata.org/entity/Q178561") for i in range(1, 30)]
        events.append(row("Q500", "", 999, date="0100-01-01T00:00:00Z", cls="http://www.wikidata.org/entity/Q198"))
        events.append(row("Q501", "", 999, date="1600-01-01T00:00:00Z", cls="http://www.wikidata.org/entity/Q5"))  # not an event class
        chosen = quiz.choose(quiz.parse("event_country", events, "Q1"), 1400, 1700)
        self.assertEqual(len(chosen), rules.KINDS["event"][0])
        self.assertNotIn("Q500", [c.qid for c in chosen])  # outside the span
        self.assertNotIn("Q501", [c.qid for c in chosen])
        self.assertEqual(chosen[0].qid, "Q1")  # most sitelinks first

    def test_kind_order_dedupes_and_anchor_excluded(self):
        cands = quiz.parse("founder", [row("Q7", "", 50, born="1200-01-01T00:00:00Z")], "Q1")
        cands += quiz.parse("person_citizen", [row("Q7", "", 50, born="1200-01-01T00:00:00Z")], "Q1")
        cands += quiz.parse("leader_state", [row("Q1", "", 50)], "Q1")
        chosen = quiz.choose(cands, 1150, 1400, exclude={"Q1"})
        self.assertEqual([(c.qid, c.kind) for c in chosen], [("Q7", "founder")])

    def test_weight(self):
        self.assertEqual(rules.weight("event", 0), 1.0)
        self.assertAlmostEqual(rules.weight("person", 999), 1.2, places=3)

    def test_queries_have_limits(self):
        for name, q in quiz.queries("Q142", 987, 2026).items():
            self.assertIn("LIMIT", q, name)
            self.assertIn("wd:Q142", q, name)


class Corpus(SimpleTestCase):
    def test_vital_titles_sections(self):
        text = "intro [[Ignored]]\n== History ==\n[[Roman Empire]] [[Mali Empire|Mali]] [[File:x.jpg]]\n== Arts ==\n[[Painting]]\n"
        self.assertEqual(corpus.vital_titles(text, ("History",)), ["Roman Empire", "Mali Empire"])
        self.assertEqual(corpus.vital_titles(text), ["Ignored", "Roman Empire", "Mali Empire", "Painting"])

    def test_merge_rows(self):
        topics = {}
        corpus.merge_rows([row("Q2277", "Roman Empire", 300, inc="-0027-01-16T00:00:00Z", part="http://www.wikidata.org/entity/Q42834")],
                          "polity", "wikidata:Q3024240", topics)
        t = topics["Q2277"]
        self.assertTrue(t.major)
        self.assertEqual(t.parts, ["Q42834"])
        self.assertEqual(corpus.cap(topics)[0].qid, "Q2277")


class Templates(SimpleTestCase):
    def test_older_branches_ask_about_less_famous_people(self):
        old, new = quiz.queries("Q7462", 960, 1279), quiz.queries("Q142", 987, 2026)
        self.assertIn(f"?sl >= {rules.MIN_SITELINKS['person_old']}", old["person_citizen"])
        self.assertIn(f"?sl >= {rules.MIN_SITELINKS['person']}", quiz.queries("Q155", 1822, 2026)["person_citizen"])
        self.assertIn("P2348", new["event_period"])

    def test_signatory_keeps_only_small_treaties(self):
        q = quiz.queries("Q155", 1822, 2026)["event_signatory"]
        self.assertIn("COUNT(DISTINCT ?s)", q)
        self.assertIn(f"?n <= {rules.MAX_SIGNATORIES}", q)
        # written order, from the anchor's own treaties: the optimizer's order timed out (ADR 0055)
        self.assertLess(q.index('hint:optimizer "None"'), q.index("?item wdt:P1891 wd:Q155"), q.index("?item wdt:P1891 ?s"))

    def test_linked_people_and_events(self):
        rows = [row("Q1", "", 40, cls="http://www.wikidata.org/entity/Q5", born="1280-01-01T00:00:00Z", died="1337-01-01T00:00:00Z"),
                row("Q2", "", 30, cls="http://www.wikidata.org/entity/Q178561", date="1235-01-01T00:00:00Z")]
        cands = quiz.parse("linked", rows, "Q184536")
        self.assertEqual([(c.qid, c.kind) for c in cands], [("Q1", "person"), ("Q2", "event")])
        self.assertEqual([c.qid for c in quiz.choose(cands, 1235, 1610)], ["Q2", "Q1"])
        self.assertIn("wd:Q5", quiz.linked_query(["Q1"]))

    def test_new_bands(self):
        self.assertEqual([rules.letter(s, 10) for s in (90, 89.9, 80, 70, 60, 59.9)], ["A", "B", "B", "C", "D", "F"])

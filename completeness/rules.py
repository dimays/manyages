"""Every number the completeness evaluation uses (ADR 0051), in one place. Changing a quiz number bumps QUIZ_VERSION;
changing a scoring number or band bumps SCORING_VERSION, so a grade always says which rules made it."""

import math

QUIZ_VERSION = "q3"  # q3: built in stages (ADR 0055); labels from the Wikibase API; a request given up is left out
SCORING_VERSION = "s2"
CORPUS_VERSION = "c2"

# ── quizzes ──

MAX_ANCHORS = 3            # mapped Wikidata items per branch the quiz is built from (best weight first)
QUIZ_TTL_DAYS = 30         # a branch's quiz is rebuilt after this
QUIZ_BRANCHES_PER_RUN = 40  # completeness_quiz plans at most N stale branches a run …
QUIZ_BACKLOG = 400         # … and none while this many query-service requests wait: branches finish one after another

# ── the query-service lane (job completeness_wdqs, ADR 0055) ──

WDQS_SLICE_SECONDS = 120   # a run starts no request after this long: the worker runs one job at a time, every 10 minutes
WDQS_SLICE_QUERIES = 80    # nor more than this many
RETRY_HOURS = (1, 6, 24)   # a failed request (a timeout, a 5xx) is asked again after 1 hour, then 6, then 24 …
MAX_ATTEMPTS = 4           # … and given up after its fourth failure: the quiz is built without it …
MAX_GIVEN_UP_SHARE = 1 / 3  # … unless more than this share of its query-service requests was given up: those wait a day
WIKI_PER_RUN = 60          # links requests (MediaWiki and Wikibase APIs) completeness_quiz makes a run
QUIZ_UNIT_KEEP_DAYS = 60   # a request no quiz asked for in this long is deleted
EXEMPT_REGIONS = ("cosmos", "life", "humans")  # deep time: no Wikidata quiz fits (as the content waves exempt them)
MIN_SITELINKS = {"event": 10, "person": 80, "person_old": 25, "idea": 10, "founder": 0, "leader": 0, "election": 30, "linked": 15}
OLD_BEFORE = 1500          # a branch starting before this asks about people with person_old sitelinks (Wikidata is thinner)
MAX_SIGNATORIES = 6        # a treaty with more signatories is a convention, not the branch's own treaty
MAX_LINKS = 1000           # links read from the anchor's English Wikipedia article (500 a request)

# kind → (cap, weight, kind order: an item found twice keeps the earlier kind)
KINDS = {
    "leader": (10, 1.0),
    "founder": (3, 1.0),
    "event": (15, 1.0),
    "idea": (4, 0.8),
    "person": (8, 0.6),
}
KIND_ORDER = list(KINDS)

EVENT_CLASSES = {
    "Q198": "war", "Q178561": "battle", "Q131569": "treaty", "Q10931": "revolution", "Q45382": "coup d'état",
    "Q40231": "election", "Q3839081": "disaster", "Q3199915": "massacre", "Q8465": "civil war", "Q188055": "siege",
    "Q625298": "peace treaty", "Q124734": "rebellion", "Q7944": "earthquake", "Q168247": "famine", "Q858439": "presidential election",
}
IDEA_CLASSES = {
    "Q2198855": "philosophical movement", "Q12909644": "ideology", "Q49773": "social movement", "Q968159": "art movement",
    "Q7257": "ideology", "Q9174": "religion", "Q1792379": "art genre",
}


def weight(kind: str, sitelinks: int) -> float:
    """The kind's weight, raised by fame: 1 + log10(1 + sitelinks) / 3 (×1 at 0 sitelinks, ×2 at 999)."""
    return round(KINDS[kind][1] * (1 + math.log10(1 + max(0, sitelinks)) / 3), 4)


# ── scoring ──

OUTCOME_SCORE = {"hit": 1.0, "elsewhere": 0.5, "partial": 0.5, "residue": 0.0, "miss": 0.0}
JUDGED_SCORE = {"covered": 1.0, "not_covered": 0.0}
MIN_ITEMS = 8              # fewer items: ungraded
BANDS = [(90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F")]  # the owner's bands (December 6, 2026)
UNGRADED = "—"
PARTIAL_JACCARD = 0.5      # title words vs label words, with a date inside the tolerance
RESIDUE_JACCARD = 0.25
MAX_CANDIDATES = 3
TITLES_PER_RUN = 2000      # Wikipedia titles resolved to QIDs a scoring run (50 a request)
KEEP_RESULT_RUNS = 8       # item results are kept for the newest N runs; grades for every run
GRADE_FRESH_DAYS = 14      # a grade older than this doesn't enter priority

# ── targeted rewrites ──

REWRITE_MIN_WEIGHT = 2.0   # a covered window's missed items must weigh this much together to queue a rewrite
REWRITE_MAX_ITEMS = 10     # missed items a rewrite's payload names, heaviest first
REWRITE_EDITS_MAX = 3      # edits of existing events one rewrite result may propose
REWRITE_EDIT_EXPIRE_DAYS = 30  # a proposed edit no reviewer decided in this long expires

# ── missing major topics as new-branch proposals ──

PROPOSALS_PER_RUN = 3      # new CORPUS-MISSING proposals a full grading may make

# ── the LLM judge (task kind judge_quiz) ──

JUDGE_ITEMS_PER_TASK = 25
JUDGE_TEXT_CHARS = 400     # each candidate's text, cut to this, in the payload


def tolerance(year: float | None) -> float:
    """How far an entry's date may be from the item's and still match: wider as the date gets older."""
    if year is None:
        return 0.0
    if year >= 1900:
        return 1
    if year >= 1500:
        return 3
    if year >= 500:
        return 10
    if year >= -1000:
        return 25
    return 100


def letter(score: float | None, items: int) -> str:
    if score is None or items < MIN_ITEMS:
        return UNGRADED
    for floor, band in BANDS:
        if score >= floor:
            return band
    return "F"


# ── the site-wide corpus ──

# group → [(class QID, sitelinks floor, include subclasses one level)]
CORPUS_CLASSES = {
    "polity": [("Q3624078", 60, False), ("Q3024240", 60, False), ("Q48349", 60, False)],
    "faith": [("Q9174", 60, False), ("Q879146", 60, False)],
    "culture": [("Q465299", 40, False), ("Q8432", 40, False)],
    "war": [("Q198", 120, False), ("Q8465", 120, False)],
    "movement": [("Q2198855", 60, False), ("Q968159", 60, False)],
}
VITAL_PAGES = [  # (page, major): links in namespace 0 become topics; read with redirects followed
    ("Wikipedia:Vital articles/Level 3", True),
    ("Wikipedia:Vital articles/Level 4/History", False),
    ("Wikipedia:Vital articles/Level 4/Philosophy and religion", False),
]
VITAL_LEVEL3_SECTIONS = ("History", "Philosophy and religion")  # only these sections of level 3
MAJOR_SITELINKS = 150
MAX_TOPICS = 5000
SITE_STATUS_SCORE = {"present": 1.0, "split": 1.0, "merged": 1.0, "mentioned": 0.5, "missing": 0.0}
MERGED_MIN_EVENTS = 3
SPLIT_MIN_SPAN_SHARE = 0.5

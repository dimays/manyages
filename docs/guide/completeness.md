---
title: Completeness
summary: How each branch gets a quiz from Wikidata and the site a corpus of the topics a history of the world must hold, both built by deterministic jobs from allowed sources only, so the live release can be graded against them.
order: 77
covers:
  - completeness/*.py
  - "!completeness/migrations/*"
  - tests/test_completeness_quiz.py
---

The content waves ([Content waves](content-waves.md)) find windows where a branch is silent. They can't say whether
what a branch does show is what a well-read person would expect: its heads of state, its wars and treaties, its
founders, ideas and best-known people. Completeness asks that, branch by branch, and asks of the whole site whether
each major topic of history has a branch at all. The decision and its reasons are
[ADR 0051](../adr/0051-completeness-quizzes-and-grades.md).

Everything here is deterministic (ADR 0003): the same Wikidata answers give the same quiz and the same corpus. No
job calls an LLM. Every request goes through `ingest.http.Fetcher` with `INGEST_USER_AGENT`, to Wikimedia's APIs
only (Wikidata's query service and the English Wikipedia MediaWiki API, both `allowed`). Britannica is
`citation_only` and is never read; nothing here touches a `browser_only` page.

## The tables

The `completeness` app's tables are evaluation data about the content, like `BranchMetric`: no fact on the site
comes from them, so they carry no Revision trigger ([Revisions](revisions.md)).

| Model | Holds |
|---|---|
| `QuizItem` | One question of a branch's quiz and its answer: kind (`leader`, `founder`, `event`, `idea`, `person`), the QID, English label, Wikipedia title, dates on the timeline's scale, sitelinks, weight, the rendered question, and the query it came from. Unique by (branch, QID). |
| `CorpusTopic` | One topic of the site-wide corpus: QID, label, group (`polity`, `faith`, `culture`, `war`, `movement`, `vital`), major or minor, sitelinks, dates, its parts (P527, P150) and, for a "History of X" article, its subjects (P1269, P921), and the sources that listed it. |
| `EvalRun`, `BranchGrade`, `ItemResult`, `Judgment`, `TopicMapping` | A grading of the live release and what it found (the scoring's own section, once it lands). |

Every number is in `completeness/rules.py`, with `QUIZ_VERSION`, `SCORING_VERSION` and `CORPUS_VERSION`: changing a
number bumps its version, so a row always says which rules made it.

## A branch's quiz

`completeness/quiz.py`, the daily `completeness_quiz` job. It rebuilds the quizzes of the 40 published branches whose
quiz is oldest (older than `QUIZ_TTL_DAYS`, 30) or missing. A branch needs a mapped Wikidata item: its
`BranchEntity` rows other than `role="member"`, best weight first, at most `MAX_ANCHORS` (3). A branch without one
has no quiz; `seed_branch_entities` and `map_branch_entities` ([Ingestion](ingestion.md)) are how it gets one.
Deep-time regions (`cosmos`, `life`, `humans`) are exempt, as in the content waves.

For each anchor, `queries()` asks about fifteen small SPARQL queries. Each starts from the bound item, reads one
property, uses `P31` directly (no `P279` paths), carries no labels and has a `LIMIT`: the query service times out on
wider shapes (a combined query for France took more than 65 seconds; the split ones take 0.2 to 32 seconds).

| Template | Asks for | Kind |
|---|---|---|
| `leader`, `leader_gov` | holders (`P39` position held, with `P580`/`P582`) of the office its head of state or government holds (`P1906`, `P1313`) | `leader` |
| `leader_state`, `leader_head` | its own head of state and government statements (`P35`, `P6`) | `leader` |
| `event_significant` | its significant events (`P793`) | `event` |
| `event_country`, `event_participant`, `event_period` | wars, battles, sieges, treaties, revolutions, rebellions, coups, elections, earthquakes, famines and massacres (`EVENT_CLASSES`) located in it (`P17`), with it as a participant (`P710`), or in its time period (`P2348`: a dynasty, an era) | `event` |
| `event_signatory` | treaties it signed (`P1891`) with at most `MAX_SIGNATORIES` (6) signatories: its own treaties, not world conventions (a sub-select counts them; the first trial gave Brazil the Metre Convention and the Safety of Life at Sea) | `event` |
| `founder`, `idea`, `idea_part` | its founders and creators (`P112`, `P170`), what influenced or inspired it (`P737`, `P941`), and movements, ideologies and religions that are part of it (`P361`) | `founder`, `idea` |
| `person_citizen`, `person_religion`, `person_movement` | people with at least 80 sitelinks (25 for a branch starting before `OLD_BEFORE`, 1500) who were its citizens (`P27`), adherents (`P140`) or members of it as a movement (`P135`), born from 40 years before its start to its end | `person` |
| `linked` | the people (`P31` human) and events (`EVENT_CLASSES`) among the articles the anchor's English Wikipedia article links, with at least 15 sitelinks: `article_links()` reads the links with their QIDs in one MediaWiki request per 500 (`generator=links`, `prop=pageprops`, at most `MAX_LINKS`, 1,000), `linked_query()` their classes and dates, 200 a query | `person`, `event` |

The `linked` template exists because Wikidata is thin for older polities: on December 6, 2026 the Mali Empire had
no office holders and one citizen with 20 sitelinks, and the Maya civilization almost nothing, while their articles
name their rulers and battles. It reads links only, never the article's text.

`parse()` turns rows into candidates (an event must be of one of `EVENT_CLASSES`, an election needs 30
sitelinks), `choose()` keeps those inside the branch's span (with the date tolerance; an undated leader, founder or
idea is kept, an undated event or person is not), one per QID (the earlier kind in `KIND_ORDER` wins; a leader's
terms are merged, first to last), best known first, twice each kind's cap. One more query (`labels_query`) reads the
English labels and articles of those and of their offices; an item without an English label is dropped
(`apply_labels`), and `choose()` applies the caps: 10 leaders, 3 founders, 15 events, 4 ideas, 8 people, 40 at most.
The anchors themselves are never asked about.

Each item's **weight** is its kind's (1.0 for leaders, founders and events, 0.8 for ideas, 0.6 for people) × (1 +
log₁₀(1 + sitelinks) / 3), and its **question** is rendered from its kind ("Who was President of France, from 1959
to 1969?"). `save()` replaces the branch's quiz in one transaction, keeping the rows of items it still asks so their
results stay linked. A branch whose query fails keeps its old quiz; the run counts the error and goes on.

Dates: `year_of()` turns Wikidata's `xsd:dateTime` into a fractional year on the timeline's scale. Wikidata's RDF
years before 1 CE are off by one against the BCE number; every tolerance there is 25 years or more, so it doesn't
matter. `rules.tolerance()` widens with age: 1 year from 1900, 3 from 1500, 10 from 500, 25 from 1000 BCE, 100
before.

## The site-wide corpus

`completeness/corpus.py`, the weekly `completeness_corpus` job. A composite of `allowed` sources:

- **Wikidata classes**, by sitelinks (`CORPUS_CLASSES`): sovereign states, historical countries and empires (≥ 60),
  religions and denominations (≥ 60), archaeological cultures and civilizations (≥ 40), wars and civil wars
  (≥ 120), philosophical and art movements (≥ 60): one `class_query` each.
- **Wikipedia's Vital articles** (`VITAL_PAGES`): level 3's History and Philosophy and religion sections (major),
  and level 4's History and Philosophy and religion pages, read as wikitext through the MediaWiki API
  (`action=parse` with `redirects`: the pages moved from `Level/4/…` to `Level 4/…`, and the old names are
  redirects with no links); `vital_titles()` keeps the article links, `wikidata.resolve_titles` turns them into QIDs
  (the `WikiTitle` cache).

`details_query` then reads, for every topic in batches of 100, its sitelinks, label, article, dates, parts
(`P527`, `P150`) and subjects (`P1269`, `P921`). A topic is **major** with ≥ 150 sitelinks or a level-3 listing.
The corpus is capped at `MAX_TOPICS` (5,000), major first, then by sitelinks; `save()` replaces it. About 70
requests a week.

## Changing it

| To change | Change | Then |
|---|---|---|
| A cap, a weight, a sitelinks floor, a class | `completeness/rules.py`, and `QUIZ_VERSION` or `CORPUS_VERSION` | `make test`; the next runs rebuild (`run_job completeness_quiz --opt branches=france` for one branch now) |
| A template | `quiz.queries()` and `quiz.parse()`, keeping one property a query and a `LIMIT` | time it against the largest branches (France, China, the United States) before merging |
| A corpus source | `rules.CORPUS_CLASSES` or `VITAL_PAGES`; a source that isn't Wikimedia needs its terms read and rated first ([Sources and terms](sources-and-terms.md)) | an ADR if the source is new |

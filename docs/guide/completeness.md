---
title: Completeness
summary: How each branch gets a quiz from Wikidata and the site a corpus of the topics a history of the world must hold, both built by deterministic jobs from allowed sources only, so the live release can be graded against them.
order: 77
covers:
  - completeness/*.py
  - "!completeness/migrations/*"
  - completeness/management/commands/completeness.py
  - tests/test_completeness_quiz.py
  - tests/test_completeness_stages.py
  - tests/test_completeness_score.py
  - tests/test_completeness_rewrites.py
  - tests/test_completeness_judge.py
  - .claude/skills/judge-quiz/SKILL.md
  - .claude/skills/eval-completeness/SKILL.md
---

The content waves ([Content waves](content-waves.md)) find windows where a branch is silent. They can't say whether
what a branch does show is what a well-read person would expect: its heads of state, its wars and treaties, its
founders, ideas and best-known people. Completeness asks that, branch by branch, and asks of the whole site whether
each major topic of history has a branch at all. The decision and its reasons are
[ADR 0051](../adr/0051-completeness-quizzes-and-grades.md); how quizzes are built in stages, with the query service in
a lane of its own, is [ADR 0055](../adr/0055-quizzes-built-in-stages.md).

Everything here is deterministic (ADR 0003): the same Wikidata answers give the same quiz and the same corpus. No
job calls an LLM. Every request goes through `ingest.http.Fetcher` with `INGEST_USER_AGENT`, to Wikimedia's APIs
only (Wikidata's query service and Wikibase API, and the English Wikipedia MediaWiki API, all `allowed`). Britannica is
`citation_only` and is never read; nothing here touches a `browser_only` page.

## The tables

The `completeness` app's tables are evaluation data about the content, like `BranchMetric`: no fact on the site
comes from them, so they carry no Revision trigger ([Revisions](revisions.md)).

| Model | Holds |
|---|---|
| `QuizItem` | One question of a branch's quiz and its answer: kind (`leader`, `founder`, `event`, `idea`, `person`), the QID, English label, Wikipedia title, dates on the timeline's scale, sitelinks, weight, the rendered question, and the query it came from. Unique by (branch, QID). |
| `CorpusTopic` | One topic of the site-wide corpus: QID, label, group (`polity`, `faith`, `culture`, `war`, `movement`, `vital`), major or minor, sitelinks, dates, its parts (P527, P150) and, for a "History of X" article, its subjects (P1269, P921), and the sources that listed it. |
| `EvalRun` | One grading of the live release: scope (`full`, or `branch:<slugs>`), the release version, the quiz and scoring versions, counts, and a summary (letters, the site-wide score, branches without a quiz). |
| `BranchGrade` | A branch's grade in a run: score (null when ungraded), letter, items, outcomes counted, and the previous full run's score. Kept for every run. |
| `ItemResult` | One item's answer in a run: outcome, its score, how it matched (`qid`, `label`, `title_date`, `judged`), the matched entry, and for residue up to 3 candidates. Kept for the newest `KEEP_RESULT_RUNS` (8) runs. |
| `Judgment` | An LLM judge's verdict on a residue item, keyed by the item and a hash of the candidates as the judge saw them (task kind `judge_quiz`, below). |
| `TopicMapping` | A corpus topic's status in a run (`present`, `split`, `merged`, `mentioned`, `missing`), the branches that hold it and the rule that decided. |

Every number is in `completeness/rules.py`, with `QUIZ_VERSION`, `SCORING_VERSION` and `CORPUS_VERSION`: changing a
number bumps its version, so a row always says which rules made it.

## A branch's quiz

`completeness/quiz.py` holds the templates and the choosing; `completeness/stages.py` builds quizzes with them, in
stages (below). A branch's quiz is rebuilt when it is missing, older than `QUIZ_TTL_DAYS` (30), or made by an older
`QUIZ_VERSION`. A branch needs a mapped Wikidata item: its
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
| `event_signatory` | treaties it signed (`P1891`) with at most `MAX_SIGNATORIES` (6) signatories: its own treaties, not world conventions (a sub-select counts them; the first trial gave Brazil the Metre Convention and the Safety of Life at Sea). `hint:optimizer "None"` keeps the written order, from the anchor's treaties: the optimizer's own order timed out at 65 s for the Achaemenid Empire, and the written one took 5 s (14 s for France) | `event` |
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
English labels and articles of those and of their offices from the Wikibase API (`wikidata.entity_labels`,
`wbgetentities`, 50 a request); an item without an English label is dropped (`apply_label_map`), and `choose()`
applies the caps: 10 leaders, 3 founders, 15 events, 4 ideas, 8 people, 40 at most. `assemble()` does these steps.
The anchors themselves are never asked about.

Each item's **weight** is its kind's (1.0 for leaders, founders and events, 0.8 for ideas, 0.6 for people) × (1 +
log₁₀(1 + sitelinks) / 3), and its **question** is rendered from its kind ("Who was President of France, from 1959
to 1969?"). `save()` replaces the branch's quiz in one transaction, keeping the rows of items it still asks so their
results stay linked.

### Built in stages

The query service is slow when it is busy, gives each client a budget of query time a minute, and answers 429 with
`Retry-After` once that is spent. On December 8, 2026 four small queries took 17 to 54 seconds each, then it asked
us to wait 2 minutes. The other steps (our database, the Wikibase and MediaWiki APIs) are quick and sturdy. So each
request is a `QuizQuery` row that keeps its answer, and two jobs share the work:

| Job | Every | Does | Services |
|---|---|---|---|
| `completeness_quiz` (`stages.run`) | 60 minutes | Plans the stalest branches (`plan`, at most `QUIZ_BRANCHES_PER_RUN`, 40, and none while `QUIZ_BACKLOG`, 400, query-service requests wait); answers `wiki` requests, the anchor's article and its links (`WIKI_PER_RUN`, 60); adds the `linked` requests the links call for; builds every quiz whose requests have all settled (`build`) | database, Wikibase API, MediaWiki API |
| `completeness_wdqs` (`stages.wdqs_slice`) | 10 minutes | Asks waiting query-service requests one at a time, oldest first, without retries, for at most `WDQS_SLICE_SECONDS` (120) or `WDQS_SLICE_QUERIES` (80); stops at the first 429 | the query service only |

- **Sharing.** A request's key is the hash of its lane and text, so branches with the same anchor and span share it.
  `want()` reuses an answer for `QUIZ_TTL_DAYS`; an older one, or one given up that long ago, is asked again.
- **The gate.** A 429 closes `JobState` `wdqs_gate` until its `Retry-After` (`WDQS_DEFAULT_WAIT`, 300 seconds,
  without one; at most `WDQS_MAX_WAIT`, an hour). While it is closed, `wikidata._sparql` raises `WdqsBusy` for every
  job that asks the query service, and the lane asks nothing. A 429 isn't counted against the request.
- **Failures.** A timeout or a 5xx is an attempt (`failed()`): the request waits `RETRY_HOURS` (1, 6, 24) and is
  given up after `MAX_ATTEMPTS` (4). A quiz is built without a given-up request, and `BranchQuiz.missing` names it.
  If more than `MAX_GIVEN_UP_SHARE` (a third) of a branch's query-service requests were given up, its old quiz stays
  and those requests are asked again a day later (`build` returns `held`).
- **Cleaning.** Requests no quiz asked for in `QUIZ_UNIT_KEEP_DAYS` (60) are deleted.
- **One branch now.** `manage.py completeness quiz --branch france --rebuild` (`stages.rebuild_now`) plans it and
  asks its requests at once, still behind the gate. The dry run (`completeness dryrun`) has no database, so it asks
  every request directly (`quiz.build_for`); its gate is held in the process.
- **The console.** The Completeness page shows the requests by lane and status, whether the gate is closed, and the
  branches waiting and built (`stages.status()`); a branch's page says when its quiz was built and without what.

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

## Grading the live release

`completeness/score.py` (pure) and `completeness/runner.py` (the rows), the daily `completeness_score` job, which runs
before `gap_waves`. It reads the **live release's snapshot** (`publish.release.live_release()`: what readers see),
never drafts. `title_qids()` maps every Wikipedia title the snapshot links or cites to its QID from the `WikiTitle`
cache, and resolves up to `TITLES_PER_RUN` (2,000) unknown ones through the MediaWiki API (50 a request). `index()`
then holds each entry (branches and events) with its QIDs, its normalized title and text, its title words and dates,
an index of words to entries, and each branch's children (`parents`).

`answer()` settles each quiz item of a branch, in order:

| Outcome | Score | When |
|---|---|---|
| `hit` | 1.0 | An entry of the branch or a branch below it links or cites the item's QID, or names its label (a phrase, at least 4 characters, a trailing "(…)" dropped). For an `event`, only events count and the date must fall inside the tolerance; for a leader, founder, idea or person, the branch's own text counts too and dates don't. |
| `elsewhere` | 0.5 | The same match on another branch: the fact is on the site, this branch doesn't show it. |
| `partial` | 0.5 | An event of the branch inside the tolerance whose title words overlap the label's by a Jaccard of at least 0.5, without the QID or the label. |
| `residue` | 0 until judged | Weaker candidates (Jaccard 0.25–0.5 inside the tolerance, or, for an event, the label named outside it): up to 3 kept for the judge. A stored `Judgment` for the same candidates (same hash) settles it: covered 1.0, not covered 0. |
| `miss` | 0 | Nothing. |

`grade()` gives 100 × Σ weight × score / Σ weight, banded A ≥ 90, B ≥ 80, C ≥ 70, D ≥ 60, F below (the owner's bands, `rules.BANDS`); a quiz under
`MIN_ITEMS` (8) is ungraded (`—`, score null, kept out of priority). The run stores every item's result and every
branch's grade with the previous full run's score, and keeps item results for the newest 8 runs.

**The corpus.** `map_topic()` decides each topic against the branches' mapped items (`BranchEntity`, best weight
first) and the snapshot:

| Status | When |
|---|---|
| `present` | One branch's main item is the topic (or, for a "History of X" article, X); or a branch named for it (its name, a trailing "(…)" qualifier dropped, is the topic's label or an alias, normalized: "Germany (reunified)" is Germany) maps it at any weight; or, with no mapping, exactly one branch is named for it. A branch that is its topic is never "merged" into itself. |
| `split` | Several branches' main item is the topic; or the main items of two or more branches are its parts (its `P527`/`P150`) or say they are part of it (`P361`, from `Entity.relations`). |
| `merged` | A branch not named for it maps it as a secondary item; or at least `MERGED_MIN_EVENTS` (3) events of one branch link it or name it in their titles; or one branch's main item is one of its parts. |
| `mentioned` | One or two events link or name it. |
| `missing` | None of these. |

The site-wide score counts present, split and merged as 1, mentioned as 0.5 and missing as 0, major topics twice, and
is banded like a branch. A mapping is a finding, never a change: branch structure changes only through the branch
rules' proposals ([Branch governance](branch-governance.md), AGENTS.md rule 12).

A run scoped to some branches (`completeness run --branch france,japan`, or the job's `branches` option) grades only
those and skips the corpus; priority reads only full runs.

## The LLM judge

What a deterministic match can't settle (residue) goes to an LLM, through the queue, under a cap
(`completeness/judge.py`). After a **full** run, `queue()` collects the run's residue items that have no judgment
for their current candidates (`pending()`), heaviest first, leaves out those already in an open `judge_quiz` task,
and batches the rest, `JUDGE_ITEMS_PER_TASK` (25) a task, at most `COMPLETENESS_JUDGE_TASKS_PER_DAY` (2) new a day
(priority 5, below every content task). Each item carries its question and answer and up to 3 candidates from the
snapshot (id, branch, title, dates, text cut to `JUDGE_TEXT_CHARS`), and the `hash` of exactly that
(`score.candidates_hash`).

The `judge-quiz` skill reads only the payload and fetches nothing; `covered` names the candidate that states the
answer. The agent API's applier (`agentapi/apply.py` → `judge.apply`) stores each verdict as a `Judgment` keyed by
the item and the hash, refusing an item or entry the task didn't offer. The next grading uses it (`method`
`judged`; covered scores 1.0, not covered 0, and a not-covered residue counts as a miss for priority and rewrites)
until the candidates change, when the item is asked again. At the defaults that is at most 50 short items a day.

## Grades in the order of work

Grades reach the agents' work in two ways, both deterministic.

**Gap priority** ([Content waves](content-waves.md#which-gaps-become-tasks)). `governance.waves.importance()` takes a
fourth part for a branch with a graded quiz: its **need**, 1 − score/100, from the newest full run younger than
`GRADE_FRESH_DAYS` (14); an ungraded branch keeps the mean of the other parts. The wave bands don't change, so the
waves still go recent first; inside a band a poorly answered branch rises. Gap order then prefers a window with more
missed quiz weight, and a gap's payload names those items (`quiz_misses`). `runner.missed_items()` is what both read:
outcome `miss`, or residue judged not covered; an unjudged residue isn't a miss yet, and `elsewhere` and `partial`
never are (the fact is on the site).

## Targeted rewrites

`completeness/rewrites.py`, the daily `completeness_rewrites` job, after `gap_waves`. For every window of the active
wave and the waves before it (the windows `gap_waves` measured, `detect()`'s `context["measured"]`: a short-lived
branch's one window included, ADR 0056) where a graded branch is alive and **not** in a
gap, it sums the weight of the missed items dated there; at `REWRITE_MIN_WEIGHT` (2.0) or more the window becomes a
**`fill_gap` task** (`created_by` `job:completeness_rewrites`, key `quiz:<branch>:<from>:<to>`, priority from the
same bands). Its payload is a gap payload with `gap.kind` `quiz` and a `quiz` key: the run, up to
`REWRITE_MAX_ITEMS` (10) missed items (question, label, QID, kind, dates, Wikipedia title), and the note that they
are leads, never sources.

`fill_gap` is reused on purpose: its schema, evidence packs (`prefetch_sources` picks the task up), independent
review, edit files, and the Review page's `needs: browser` path (a missed item whose only readable support is
`browser_only` waits for the owner: ADR 0046) all apply unchanged. A rewrite reaches the site only as a reviewed,
cited draft. The `fill-gaps` skill's "Quiz leads" section tells the agent what to do with one.

Caps: `COMPLETENESS_TASKS_PER_DAY` (3, env), counted on its own beside `FILL_GAP_TASKS_PER_DAY`;
`max_open_per_branch` workable open `fill_gap` tasks per branch, shared with `gap_waves` (`waves.open_by_branch()`:
a task waiting for a person doesn't count, and its window stays suppressed, counted `parked`: ADR 0056); ADR 0026's
retry rules by key (180 days after `nothing_notable`, 60
after a write, 30 after a failure). A queued rewrite whose window no longer misses enough is cancelled. Without a
fresh full run the job does nothing.

**Editing existing events.** A quiz task's result may also carry up to `REWRITE_EDITS_MAX` (3) `edits` of the
window's existing events (`completeness/rewrite_edits.py`, the owner's decision of December 6, 2026). `propose()`
refuses an edit on another branch, outside the window, on an entry neither published nor in review, with nothing to
change, without an added cite, or with an added cite that `GET policy` doesn't let agents read (`may_fetch`) or
without a verbatim excerpt (the agent API also checks it against the evidence store, as for every excerpt). The
schema has no `remove_cites`, so every existing cite stays. Each edit becomes a `RewriteEdit` row (completeness app,
not canonical) with the old values (`before`) and its kind (`classify()`): **additive** when only `text` changes and
the old text's normalized words survive in order inside the new text; **changing** otherwise.

**The stricter review.** Every rewrite edit goes to the round's independent reviewer (`GET rewrite-edits`, the
`run-round` skill's "Rewrite edits"). `review_ops()`, run by `edits/check` and `edits/apply` before
`timeline.edits`, reads the ops naming `rewrite_edit`: an `edit` op accepts the edit only exactly as proposed and
never from its proposer; a `reject` op declines it and is dropped from the file, so it never retracts the entry. An
accepted additive edit stays in the file and is applied with it; an accepted changing edit leaves the file and is
held (`reviewed`) for the owner's Review page, where approve applies it through the edit-file path as
`human:<username>` (`apply_held`) and deny declines it ([The operations console](operations-console.md#review)).
`record()` marks the decisions in the same transaction as the edit file. A proposal no reviewer decides in
`REWRITE_EDIT_EXPIRE_DAYS` (30) expires (`expire()`, run by `completeness_rewrites`). No path publishes an edit
straight from a rewrite task.

## Missing major topics as new-branch proposals

`completeness/proposals.py`, after every full grading (the owner's decision, refining ADR 0011). The run's
**missing major** topics, most sitelinks first, become `BranchProposal` rows of kind `new`, rule `CORPUS-MISSING-v1`,
key `CORPUS-MISSING:<QID>`, through branch governance's own `governance.review._propose` (so each gets its
`review_branch_proposal` task and the usual hysteresis; [Branch governance](branch-governance.md)), created by
`job:completeness_score`. The evidence carries the corpus item (QID, label, group, sitelinks, dates, Wikipedia
title, sources) and the mapping; the operations are `NEW-BRANCH`'s (`create_branch` with placeholders the reviewing
agent fills, `map_entity`). At most `PROPOSALS_PER_RUN` (3) new ones a run. `blocked()` skips a topic with an open,
accepted or applied proposal under `CORPUS-MISSING:<QID>` or `NEW-BRANCH:<QID>`, and **never proposes again a topic
rejected under either key** (no cool-down). An open proposal whose topic is no longer missing is withdrawn and its
queued task cancelled; `branches review` withdraws only its own. Nothing creates a branch: `branches apply` does,
after an agent's review and the owner's decision.


## The command

`manage.py completeness`:

- `report [--branch <slug>] [--json]`: the newest run (the site score, letters, the weakest branches), or one
  branch's items and outcomes;
- `quiz --branch <slug> [--rebuild]`: a branch's quiz, rebuilt from Wikidata first with `--rebuild`;
- `run [--branch …]`: grade now (the job, once, judge tasks included for a full run);
- `dryrun --snapshot content.json --branch slug=QID … [--corpus] [--out report.json]`: **no database**. Quizzes from
  Wikidata for the named branches and anchors, graded on a snapshot file; with `--corpus`, the corpus built and mapped
  too, each branch's main item taken from its first Wikipedia citation (there are no `BranchEntity` rows without a
  database, so split and merged are undercounted). The Fetcher decides from the publishers' defaults in
  `evidence/publishers.py`; titles are cached in a JSON file (`--titles-cache`).

The page that shows the grades is in [The operations console](operations-console.md#completeness).

## The skills

- `.claude/skills/eval-completeness/`: for the owner's sessions. Reads stored grades (the console, `completeness
  report`) or runs a dry run on a snapshot for a few branches, and reports letters, scores, the heaviest misses and
  the corpus mapping; never grades with an LLM, never runs the whole site's quizzes in a dry run.
- `.claude/skills/judge-quiz/`: the `judge_quiz` tasks (above). It runs **on its own**, not in the daily round (the
  owner's decision): a daily cloud routine in the `manyages-work` environment at 09:30 UTC, after the round and the
  grading, following the skill's "The daily routine" (check the token's scope, claim and complete at most 2 tasks,
  summarize), with its own token scoped to `judge_quiz` only, `MANYAGES_TOKEN_JUDGE`. The owner makes the token and
  the routine (manual procedure 22); the code makes neither.

## Changing it

| To change | Change | Then |
|---|---|---|
| A cap, a weight, a sitelinks floor, a class | `completeness/rules.py`, and `QUIZ_VERSION` or `CORPUS_VERSION` | `make test`; the next runs rebuild (`manage.py completeness quiz --branch france --rebuild` for one branch now) |
| How hard the query service is asked | `rules.WDQS_SLICE_SECONDS`, `WDQS_SLICE_QUERIES`, `RETRY_HOURS`, `MAX_ATTEMPTS`; the job's interval in `ingest/job_defs.py` | `tests/test_completeness_stages.py`; ADR 0055 amended |
| A template | `quiz.queries()` and `quiz.parse()`, keeping one property a query and a `LIMIT` | time it against the largest branches (France, China, the United States) before merging |
| How many proposals a run, which topics | `rules.PROPOSALS_PER_RUN`; `proposals.blocked()` | `tests/test_completeness_rewrites.py` (`ProposalTests`); ADR 0051 amended |
| What a rewrite edit may change, or its review | `rewrite_edits.propose()`, `classify()`, `review_ops()`; the `REWRITE_EDIT` schema in `agentapi/schemas.py` | `RewriteEditTests`; the `fill-gaps` and `run-round` skills; ADR 0051 amended |
| How grades enter priority, a rewrite's floor or cap | `waves.completeness_need()` / `GAP_RULES["completeness_need"]`; `rules.REWRITE_MIN_WEIGHT`, `REWRITE_MAX_ITEMS`; `COMPLETENESS_TASKS_PER_DAY` | `tests/test_completeness_rewrites.py`; ADR 0051 amended |
| A scoring rule, a band, a tolerance | `rules.py` (`OUTCOME_SCORE`, `BANDS`, `tolerance`, the Jaccard floors) and `SCORING_VERSION`; `score.py` for a new outcome | `tests/test_completeness_score.py`; ADR 0051 amended for a band or a formula |
| A corpus source | `rules.CORPUS_CLASSES` or `VITAL_PAGES`; a source that isn't Wikimedia needs its terms read and rated first ([Sources and terms](sources-and-terms.md)) | an ADR if the source is new |

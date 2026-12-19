# 0051 — Completeness: a quiz per branch and a corpus for the site, graded deterministically

**Status:** proposed (December 2026; the owner asked for a completeness evaluation, and decided its open questions on December 6); amends [0026](0026-content-waves.md) (gap priority takes a branch's quiz grade into account); refines [0011](0011-branch-governance.md) (missing major topics become new-branch proposals) and [0046](0046-the-owners-review-queue.md) (rewrite edits that change existing text wait on the Review page); refined by [0055](0055-quizzes-built-in-stages.md) (quizzes built in stages, the query service in its own lane); refined by [0056](0056-gap-engine-restarted.md) (rewrites use the same open count and measured windows)

## Context

The timeline has about 386 branches and 5,400 events. The content waves (ADR 0026) find windows where a branch is
silent or thin next to its peers, but nothing says whether what a branch *does* show is what a well-read person
would expect: its heads of state, its wars and treaties, its founders and ideas. Nor does anything say whether a
major topic of history has a branch at all, or is folded into another one. The owner asked for:

1. a quiz for every branch, checked against what the live site shows, with a letter and a numeric grade that feed
   the priority deciding what is filled next, and targeted rewrites when a covered period still misses what the
   quiz asks;
2. a site-wide quiz against a broad established corpus, saying whether each topic has a branch, and when it is
   covered but organized differently (split across branches, or merged into one);
3. the grades in the operations console.

Two constraints shape everything. The owner's Claude plan usage is the scarce resource, so quizzes and scoring are
deterministic jobs and an LLM sees only what they can't settle (ADR 0003). And the sources: Britannica is
`citation_only` and never fetched; `browser_only` pages are read only by the owner on the Review page (ADR 0046);
only rated, `allowed` sources are read by a job (ADR 0013, 0036, 0037, 0042, 0044, 0049). Wikidata (CC0, its
entity and SPARQL APIs) and Wikipedia (the MediaWiki API) are `allowed` and are already read by the routing and
gap-pointer jobs through the one `Fetcher`, with the honest `INGEST_USER_AGENT`.

## Decision

### Quiz sources and items (`completeness/quiz.py`, job `completeness_quiz`)

A branch's quiz is built from **Wikidata and the anchor's English Wikipedia article**, through `ingest.http.Fetcher`
and `ingest.wikidata`, from the branch's mapped items (`BranchEntity`, not `role="member"`, best weight first, at most
3). A branch with no mapped item has no quiz (it is listed as *unmapped*; `seed_branch_entities` and
`map_branch_entities` already exist to fix that). For each mapped item, fixed templates ask for:

| Item kind | Templates (on the mapped item `?b`) | Cap | Weight |
|---|---|---|---|
| `leader` | holders (P39) of the offices its head of state or government holds (P1906, P1313); its P35 and P6 statements | 10 | 1.0 |
| `event` | P793 significant events; wars, battles, sieges, treaties, revolutions, rebellions, coups, elections (≥ 30 sitelinks), earthquakes, famines and massacres (P31, no P279 paths) located in it (P17), with it as a participant (P710), or dated in its time period (P2348); treaties it signed with at most 6 signatories (P1891: a bilateral or regional treaty, not a world convention); all inside the branch's span | 15 | 1.0 |
| `founder` | P112 founded by, P170 creator | 3 | 1.0 |
| `idea` | P737 influenced by, P941 inspired by; movements, ideologies and religions that are part of it (P361) | 4 | 0.8 |
| `person` | humans with P27 citizenship, P140 religion or P135 movement = `?b`, born from 40 years before its start to its end, with ≥ 80 sitelinks (≥ 25 for a branch starting before 1500, where Wikidata is thinner) | 8 | 0.6 |
| `person`, `event` (linked) | the people and events the anchor's English Wikipedia article links (MediaWiki `generator=links`, at most 1,000 links), with ≥ 15 sitelinks and dates inside the span | shares the caps above | as above |

The linked template exists because Wikidata alone is thin for older polities: on December 6, 2026 the Mali Empire
had no office holders and one citizen with ≥ 20 sitelinks, and the Aztec Empire and the Maya civilization had almost
nothing; their Wikipedia articles name their rulers and battles. It reads only links (titles resolved to QIDs in the
same call), never article text.

Each candidate's dates are its own (P585, P580/P582, P571/P576, P569/P570); its sitelinks count orders it; ties
by QID. The caps (40 items at most) and the weights are in `completeness/rules.py` with `QUIZ_VERSION`. A quiz is
stored with every row it came from (`QuizItem.source`), so scoring never calls Wikidata. Each item carries a
question rendered from its template ("Who was President of France, from 1959 to 1969?") for people to read; the
answer is the item (QID, label, dates). Each template is its own small query (one property, `P31` without `P279`
paths, no labels, a `LIMIT`), and one more query reads the chosen items' labels: the query service timed out on
combined shapes (more than 65 s for France; split, 0.2 to 32 s). A quiz costs about 17 SPARQL requests and 1 to 2
MediaWiki requests an anchor.

### Scoring (`completeness/score.py`, job `completeness_score`)

Scoring reads the **live release's snapshot** (`publish.release.live_release()`, what readers see), never the
database's drafts. It indexes every published entry: the QIDs of the Wikipedia articles it links or cites
(`ingest.WikiTitle`, resolved by `wikidata.resolve_titles` for titles not yet known, capped per run), the
normalized words of its title and text, and its dates. Each quiz item is answered in order:

1. **hit** (1.0): an event of the branch or a branch below it (`parents`) links or cites the item's QID, or names
   its label or an alias in its title or text, with a date inside the tolerance; for a `leader`, `person`,
   `founder` or `idea`, a mention anywhere in the branch's own entries (branch text included) counts.
2. **elsewhere** (0.5): the same match, but on another branch. The fact is on the site; this branch doesn't show it.
3. **partial** (0.5): a date inside the tolerance and a title whose words overlap the label's by a Jaccard of at
   least 0.5, but neither QID nor label.
4. **residue** (0 until judged): a weaker candidate (Jaccard 0.25–0.5 inside the tolerance, or a label match out
   of it). Up to 3 candidate entries are kept for the judge.
5. **miss** (0).

The date tolerance widens with age: 1 year from 1900, 3 from 1500, 10 from 500, 25 from 1000 BCE, 100 before.

**Grade** = 100 × Σ wᵢsᵢ / Σ wᵢ, where wᵢ is the item kind's weight × (1 + log₁₀(1 + sitelinks) / 3) and sᵢ the
outcome's score. Bands (the owner's, December 6, 2026): **A** ≥ 90, **B** ≥ 80, **C** ≥ 70, **D** ≥ 60, **F** below. A quiz with fewer than 8
items is **ungraded** (shown, never used for priority). A residue item judged covered scores 1.0, judged
not covered 0.

### The site-wide corpus (`completeness/corpus.py`, job `completeness_corpus`)

A composite, **all from `allowed` sources**:

- Wikidata classes, by sitelinks (a fame proxy): sovereign states Q3624078 and historical countries Q3024240 and
  empires Q48349 (≥ 60), religions Q9174 and denominations Q879146 (≥ 60), archaeological cultures Q465299 and
  civilizations Q8432 (≥ 40), wars Q198 (≥ 120), philosophical Q2198855 and art Q968159 movements (≥ 60);
- Wikipedia's Vital articles: level 3's History and Philosophy and religion sections, and level 4's History and
  Philosophy and religion pages (MediaWiki API, wikitext links only, redirects followed: the pages moved from
  `Level/4/History` to `Level 4/History`, which is why the first trial read 0 topics), each title resolved to its
  QID.

Britannica's index is not used: it is `citation_only`. Each topic is **major** (≥ 150 sitelinks, or a level-3 vital
article) or **minor**. The corpus is capped at 5,000 topics, kept in `CorpusTopic` with its source.

### Present, missing, split, merged (`completeness/score.py`, `map_topic`)

For each topic, against the snapshot and `BranchEntity`:

- **present**: one branch maps the topic's QID as its main item (its best-weight, non-member `BranchEntity`); or a
  branch maps it at a lower weight **and** is named for it (its name is the topic's label or an alias, normalized);
  or, with no mapping, exactly one branch is named for it. The topic's grade is that branch's. (The first trial
  reported France as "merged into `france`": a branch that maps its own topic at a lower weight is the topic, not a
  merge.)
- **split**: two or more branches map it, or two or more branches' main items are parts or successors of it
  (P361 part of = topic, or the topic's P527 has part / P150 subdivisions, from `Entity.relations` and the
  corpus query), covering at least half of its span between them. "China" across its dynasties is split.
- **merged**: no branch of its own, but a branch not named for it maps it as a secondary item, or at least 3 events
  of one branch link it or name it in their titles. "Wessex" inside an Anglo-Saxon branch is merged.
- **mentioned**: 1 or 2 events link or name it, with no branch.
- **missing**: none of these.

The site-wide score counts present, split and merged as 1.0, mentioned as 0.5, missing as 0, major topics twice,
banded like a branch. The mapping never changes structure itself: branch structure still changes only through
proposals that a reviewer and the owner decide (ADR 0011, AGENTS.md rule 12).

### Missing major topics become new-branch proposals (refines ADR 0011)

The owner decided that a **missing major** topic should be reviewed like any new branch. After each full grading,
`completeness/proposals.py` turns the heaviest missing major topics (most sitelinks first) into `BranchProposal`
rows of kind `new`, rule `CORPUS-MISSING-v1`, key `CORPUS-MISSING:<QID>`, through branch governance's own
`_propose` (so a `review_branch_proposal` task follows, with its hysteresis), created by `job:completeness_score`.
Each carries the corpus item (QID, label, group, sitelinks, dates, its sources) and the evidence (that no branch maps
or is named for it, the events that mention it, its parts that are branches) and the same operations as
`NEW-BRANCH` (`create_branch` with placeholders an agent fills, `map_entity`). Caps and rules:

- at most `PROPOSALS_PER_RUN` (3) new proposals a run;
- never a topic with an open, accepted or applied proposal under either key (`CORPUS-MISSING:<QID>` or
  `NEW-BRANCH:<QID>`);
- **never again a topic the owner rejected** under either key (no cool-down, unlike the branch rules);
- `branches review` withdraws only its own proposals, so it never touches these; completeness withdraws its open
  proposal when the topic stops being missing.

Nothing creates a branch: `branches apply` does, after an agent's review and the owner's decision.

### Storage (`completeness` app, not canonical)

`EvalRun` (scope, release version, quiz and scoring versions, counts, summary), `QuizItem` (branch, kind, QID,
label, aliases, dates, sitelinks, weight, question, source rows, quiz version; regenerated every 30 days),
`BranchGrade` (run, branch, score, letter, items by outcome, previous score), `ItemResult` (run, item, outcome,
method, matched entry, candidates), `Judgment` (item, candidate entries' content hash, verdict, the task), and
`CorpusTopic` / `TopicMapping` (status, branches, detail). These are evaluation data about the content, like
`BranchMetric`: no Revision trigger, since no fact on the site comes from them. Item results are kept for the
last 8 runs; grades for every run.

### LLM judge for the residue (task kind `judge_quiz`, skill `judge-quiz`, its own routine)

`completeness_score` batches residue items, up to 25 a task, into `judge_quiz` tasks: each item's question and
answer, and its candidates' title, date and text from the snapshot. The judge reads only the payload, fetches
nothing, and returns `{"verdicts": [{"item", "verdict": "covered" | "not_covered", "entry", "note"}]}`. At most
`COMPLETENESS_JUDGE_TASKS_PER_DAY` (2) new tasks a day. A verdict is kept by (item, candidates' content hash), so it
is reused until those entries change. A verdict is evaluation data, never a fact: it adds nothing to the site.

**It runs on its own, not in the daily round** (the owner's decision): a small daily cloud routine in the
`manyages-work` environment follows the `judge-quiz` skill's routine section (claim `judge_quiz` tasks until none
is left or 2 are done, complete each, report), with its own token scoped to `judge_quiz` only
(`MANYAGES_TOKEN_JUDGE`). It is scheduled after the day's grading, so the tasks it finds are fresh. The owner makes
the token and the routine (manual procedure 22: the token `quiz-judge`, the variable, the routine at 09:30 UTC); nothing in the code does. Until the routine runs, residue counts 0.

### Targeted rewrites (`completeness/rewrites.py`, job `completeness_rewrites`)

A **covered** window (not a gap in ADR 0026's sense) whose missed items (outcome `miss` or judged not covered; not
`elsewhere`, not `partial`) carry a weight of at least 2.0 between them queues a **`fill_gap` task** with
`payload["quiz"]`: the window, the missed items (question, QID, label, dates, Wikipedia title), the window's
existing events, and the instruction to write only what the agent's own sources support. `fill_gap` is reused on
purpose: its schema, evidence packs (`prefetch_sources`), independent review, edit files and the Review page's
`needs: browser` path all apply, so a rewrite reaches the site only as a reviewed, cited draft. A missed item whose
only readable sources are `browser_only` is released by the agent with `{"needs": "browser"}` and waits on the
owner's Review page (ADR 0046). The dedupe key is `quiz:<branch>:<from>:<to>`; ADR 0026's retry rules apply to it
(180 days after `nothing_notable`, 60 after a write, 30 after a failure). Caps: `COMPLETENESS_TASKS_PER_DAY`
(3, its own count beside `FILL_GAP_TASKS_PER_DAY`), one open `fill_gap` task per branch (shared with the waves),
and only the active wave's span and those before it.

**Rewrites may edit existing events** (the owner's decision), under a stricter review than new drafts. A quiz
`fill_gap` result may carry, besides new events, up to 3 `edits` of existing events of its branch in its window
(`title`, `text`, `when`, `y`, `end`, and `add_cites`; never `remove_cites`, never another branch's event). The
agent API refuses an edit unless every added cite is a page `GET policy` lets agents read (`may_fetch`), with a
verbatim excerpt of at most 25 words (checked against the evidence store), and unless the edit keeps every existing
cite. Nothing canonical changes when the task completes: each edit becomes a `RewriteEdit` row (completeness app,
not canonical), classified deterministically:

- **additive**: only `text` changes, and the old text's words survive in order in the new text (a sentence added,
  nothing removed or reworded), plus added cites;
- **changing**: anything else: a title, a date, removed or reworded text.

**The stricter rule** (recorded here as the owner asked): every rewrite edit goes to the round's **independent
reviewer** like other drafts, who reads every added cite and may accept it only as proposed, with an `edit` op
naming `rewrite_edit` in the edit file (a `reject` op naming it declines it and never retracts the entry). The
agent API refuses a reviewer who wrote the task. An **additive** edit the reviewer accepts is applied by the edit
file, through `timeline.edits`. A **changing** edit the reviewer accepts is **not** applied: it is held for the
**owner's Review page**, where it is applied only if the owner approves it (as `human:<user>`, through the same
edit-file path), and retracted or deferred otherwise. So a rewrite never removes or changes an existing claim
without both an independent agent reviewer and the owner, and no edit is ever published straight from a rewrite
task. A proposed edit no reviewer has decided in 30 days expires.

### Grades in priority (amends ADR 0026)

`governance.waves.importance` gains a fourth part, **need** = 1 − score/100, for branches with a graded quiz
(ungraded branches keep the mean of the other parts). The wave bands are unchanged, so the waves still go recent
first; inside a band, a famous branch that answers its quiz poorly now comes before an equally famous one that
answers it well. Gap ordering also prefers a window with more missed quiz items (a tie-breaker after importance),
and a `fill_gap` payload names those items. The grade is read from the newest full `EvalRun`; a stale one (older
than 14 days) is ignored.

### Schedule and cost

| Job | Interval | Per run |
|---|---|---|
| `completeness_corpus` | weekly | about 12 class queries, 3 MediaWiki calls, 30 title batches and 50 detail queries |
| `completeness_quiz` | daily | quizzes for the 40 stalest branches: about 600 SPARQL queries, one at a time |
| `completeness_score` | daily, before `gap_waves` | the snapshot, about 100 title resolutions (50 a call), up to 2 judge tasks, up to 3 new-branch proposals |
| `completeness_rewrites` | daily, after `gap_waves` | up to 3 `fill_gap` tasks; expires stale rewrite edits |
| the judge routine (cloud, not a job) | daily, after the grading | up to 2 `judge_quiz` tasks |

A full refresh of every quiz is about 6,500 Wikidata and 500 MediaWiki requests spread over 10 days; scoring a release is local work.
LLM cost is bounded by the caps: at most 2 judge tasks (about 50 short items, in their own routine), 3 rewrite tasks
and 3 new-branch reviews a day, the rewrites and reviews being ordinary round work. Nothing in the evaluation itself
calls an LLM.

### Console

`/ops/completeness/`: the site-wide score and letter, the distribution of branch letters, a table of branches
(letter, score, items by outcome, change since the last run, unmapped flagged), each branch's quiz with every
item's outcome and matched entry, and the corpus mapping by status (missing majors first, then split and
merged), and a page per branch (`/ops/completeness/<slug>/`) with its quiz, every item's outcome and matched entry,
and its grade history. The sidebar gains a ninth item for it (the owner agreed).

## Consequences

- The grade measures agreement with what Wikidata knows and is famous for, not historical importance. Wikidata's
  coverage is uneven (recent, European and Anglophone items are richer), so quizzes are capped and weighted by
  kind, and the grade only reorders branches inside a wave band.
- A branch the routing mapped badly gets a misleading quiz. Unmapped and poorly mapped branches show on the page,
  and the fix is the existing `map_branch_entities` path, not a quiz override.
- Split and merged are reported, not acted on. Missing major topics become proposals, never branches: structure
  stays with the proposals' reviewers and the owner (ADR 0011).
- Rewrite edits add a second gate for changes: the owner's Review page gets a new kind of item.
- Eight new tables, four jobs, one task kind, two skills and one cloud routine. No change to the snapshot format or
  the site.

## Alternatives

- **An LLM writes the quizzes**: richer questions, but a cost on every branch every month and not reproducible.
  Rejected (ADR 0003).
- **Britannica's index as the corpus**: `citation_only`; never fetched. Rejected.
- **A new task kind for rewrites**: would need its own schema, applier, evidence packs and review path. `fill_gap`
  with a `quiz` payload has all of them.
- **A second independent agent reviewer for changing rewrite edits** (the other rule the owner offered): cheaper
  for the owner, but two agents reading the same pages share the same blind spots. A change to an existing,
  reviewed claim is the riskiest edit the platform makes, so it waits for a person.
- **Grade as its own priority band**: would let quiz work jump ahead of the active wave. Rejected: the waves stay
  the order of work.

---
name: eval-completeness
description: Run and report the ManyAges completeness evaluation (ADR 0051) for the owner. Grade one branch or the whole site against its Wikidata quizzes and the site-wide corpus, either from the stored grades (the console, manage.py completeness report) or as a dry run on a release snapshot with no database, and report letters, scores, what each branch misses, and missing, split and merged topics. Use when asked how complete a branch or the timeline is, to evaluate completeness, to grade branches, or to check the quiz for a branch.
---

# Evaluate completeness

The evaluation is deterministic and lives in the code: `completeness/` (quizzes from Wikidata, a corpus from Wikidata
and Wikipedia's Vital articles, grading against the live release), explained in `docs/guide/completeness.md` and
decided in ADR 0051. This skill runs it and reports; it judges nothing itself and spends no LLM effort on grading.
**Never grade with an LLM.** The `judge-quiz` skill handles the residue, through the queue, under its cap.

Read `AGENTS.md` first. The rules that matter here: Wikidata and Wikipedia only, through the project's Fetcher with
the honest `INGEST_USER_AGENT`; Britannica is `citation_only` and never read; no browser for source pages. Don't touch
Heroku config or production data, and don't start Docker without asking the owner.

## 1. Pick the source of grades

| The owner wants | Use | Needs |
|---|---|---|
| The grades the platform holds now | the console's Completeness page (`https://data.manyages.com/ops/completeness/`, and `/ops/completeness/<slug>/`), or `manage.py completeness report [--branch <slug>]` | the owner's console login, or a shell with the database (`heroku run` is the owner's to run) |
| A fresh grading of the live release | the console's **Grade now…** (the `run_job` action for `completeness_score`, `branches` option for one branch), or `manage.py completeness run [--branch a,b]` | an operator, or a shell with the database |
| A quick look without any database | `manage.py completeness dryrun` on a snapshot (below) | network to Wikidata; a release snapshot |

Prefer what is stored: it costs nothing. A dry run asks Wikidata about 15 SPARQL queries a branch, plus about 100
MediaWiki requests the first time (titles are cached in `--titles-cache`); `--corpus` adds about 70 more.

## 2. A dry run, no database

```bash
make release-pull                       # mirror the latest release to var/releases/latest/ (needs the releases store)
uv run python manage.py completeness dryrun --snapshot var/releases/latest/content.json \
  --branch france=Q142 --branch japan=Q17 --out var/completeness-dryrun.json
uv run python manage.py completeness dryrun --snapshot var/releases/latest/content.json --corpus --out var/completeness-site.json
```

Each `--branch` is `slug=QID`, the branch's main Wikidata item. With a database, its `BranchEntity` rows say it;
without one, take it from the branch's Wikipedia article (Wikidata's "Wikidata item" link, read through the API) and
say in the report that you chose it. A wrong anchor gives a meaningless quiz: name the anchor next to every grade.
With `--corpus`, each branch's main item is its first Wikipedia citation's QID (no `BranchEntity` rows), so split and
merged are undercounted: say so.

The query service sometimes answers 429 or times out; the Fetcher waits and retries, and a failed template is
reported and skipped. Don't loop it faster, and don't run the whole site's quizzes in a dry run: grade a handful of
branches, and leave the full run to the `completeness_quiz` and `completeness_score` jobs.

## 3. Report

For each branch: its letter and score, the anchor, items by outcome (`hit`, `elsewhere`, `partial`, `residue`,
`miss`), and the heaviest misses as questions with their answers (and, for `elsewhere`, the branch that has it: a
sign of organization, not a gap). For the site: its letter and score, topics by status (present, split, merged,
mentioned, missing), and the major missing topics. Say which release the grades are for, which rules versions
(`QUIZ_VERSION`, `SCORING_VERSION`), and what you couldn't do (failed templates, a stale run).

Don't act on the findings yourself: missed items become `fill_gap` tasks through `completeness_rewrites` under its
cap, and branch structure changes only through branch governance's proposals (ADR 0011). Suggest, don't change.

# 0055 — Quizzes built in stages: the Wikidata Query Service in a lane of its own

**Status:** proposed (December 2026; the owner asked on December 8 to pause and fix the quiz job, and to isolate the rate-limited steps; on the same day, after the first slices in production, the owner moved the lane from every 30 minutes to every 10); refines [0051](0051-completeness-quizzes-and-grades.md)

## Context

The `completeness_quiz` job (ADR 0051) built each branch's quiz in one go: about 17 SPARQL queries an anchor to the
Wikidata Query Service (WDQS), one or two MediaWiki requests for the anchor's article links, and one more query for
labels, then the quiz. It ran once a day in the worker, 40 branches a run. Its first two runs in production built
nothing:

- **December 7.** A deploy restarted the worker 11 minutes into the run, and the run was marked interrupted. No
  branch had finished.
- **December 8.** A manual re-run asked 3 branches (`abbasid`, `achaemenid`, `advaita-vedanta`) in 17 minutes and
  failed all 3. The query service answered 502, 504 and read timeouts at its 60-second limit, and twice 429 "Too
  Many Requests" with `Retry-After: 60`. The fetcher waited out each one and tried again. A single failed template
  threw away a branch's other answers, so nothing was saved. It was stopped, and the job was paused.

Timing the templates by hand that afternoon, at 3 seconds apart, gave 17, 32, 36 and 54 seconds for four queries on
the Achaemenid Empire, two of which return nothing. Then a 429 with `Retry-After: 120`. The service was slow for
every query, small or large. WDQS gives each client a budget of query time a minute; a slow service spends it in a
few queries, and then it refuses. So the number of requests we send it matters more than their shapes. A job that
waits out every refusal also blocks the worker, which runs one job at a time: 40 branches at that pace is about
4 hours, with the RSS, portal and processing jobs waiting behind it.

The steps of a quiz don't all depend on that service:

| Step | Service | Behaviour |
|---|---|---|
| Plan: the branch's anchors and span | our database | instant |
| The 15 template queries an anchor | WDQS | rate-limited, slow when busy |
| The anchor's English Wikipedia article | Wikibase API (`wbgetentities`) | sturdy, `maxlag` |
| The QIDs that article links | MediaWiki API | sturdy, `maxlag` |
| The linked items' classes and dates (`linked_query`, 200 a query) | WDQS | light `VALUES` queries |
| The chosen items' labels and articles | Wikibase API (was WDQS, `labels_query`) | sturdy |
| Choose and save | our database | instant |

## Decision

**Each request is a row, and the query service has a lane of its own.** `completeness/stages.py`:

- **`QuizQuery`**: one request (lane `wdqs` or `wiki`, anchor, template, text) and its answer (`rows`). Its key is
  the hash of the request, so branches that ask the same thing share it. An answer is reused for `QUIZ_TTL_DAYS`
  (30). A slow or failed request is asked again on its own; the answers its quiz already has are kept.
- **`BranchQuiz`**: one branch's build, `waiting` or `built`: its anchors, span and request keys, when it was built,
  and the requests it was built without (`missing`).
- **`completeness_quiz`** (every 60 minutes, `stages.run`) never calls the query service:
  1. plans the stalest branches (missing first, then the oldest; not the exempt regions), at most 40 a run, and
     none while `QUIZ_BACKLOG` (400) query-service requests wait, so branches finish one after another;
  2. answers `wiki` requests (the anchor's article through `wbgetentities`, then its links), 60 a run;
  3. adds the `linked` requests those links call for;
  4. builds every waiting quiz whose requests have all settled: candidates from the stored answers, labels from
     `wbgetentities` (50 a request), `choose()`, `save()`.
- **`completeness_wdqs`** (every 10 minutes, `stages.wdqs_slice`) asks the waiting query-service requests one at a
  time, oldest first, with no retries of its own. It starts no request after `WDQS_SLICE_SECONDS` (120) or
  `WDQS_SLICE_QUERIES` (80), so it holds the worker for 3 minutes at most (the last request may take the service's
  60 seconds).
- **One gate for every job.** A 429 closes the gate (`JobState` `wdqs_gate`) until its `Retry-After` (300 seconds
  without one, at most an hour). While it is closed, `ingest.wikidata._sparql` raises `WdqsBusy` for every caller:
  this lane, the corpus, entity facts, images, prefetch, and a one-off `run_job`. The lane stops at the first 429.
  A 429 is not a request's fault and doesn't count against it.
- **Failures wait.** A timeout or a 5xx counts one attempt; the request is asked again after 1, 6 and then 24
  hours, and given up after the fourth failure (`RETRY_HOURS`, `MAX_ATTEMPTS`). A quiz is built without a given-up
  request and names it (`BranchQuiz.missing`, on the branch's console page). If more than a third of a branch's
  query-service requests were given up, the old quiz stays, and those requests are asked again a day later.
- **Labels come from the Wikibase API**, which is sturdier than the query service and takes `maxlag`. The anchor's
  article title comes from the same call. That moves about 4 requests a branch off the query service.
- `QUIZ_VERSION` becomes `q3`: the labels' source changed, and a quiz may now be built without a request.
- `manage.py completeness quiz --branch X --rebuild` plans one branch and asks its requests at once
  (`stages.rebuild_now`), still behind the gate. The no-database dry run (`completeness dryrun`) asks every request
  directly (`quiz.build_for`), also behind the gate.
- The console's Completeness page shows the requests by lane and status, the gate, and the branches waiting and
  built; a branch's page says when its quiz was built and what it was built without.

One template changes. Timed again later that day, 14 of the Achaemenid Empire's 15 templates took 0.1 to 14
seconds, but `event_signatory` timed out at 65 seconds, and the next query but one was refused with a 429: one
slow query spends the budget for the rest. Its sub-select now carries `hint:Query hint:optimizer "None"`, so the
service starts from the anchor's own treaties instead of every signatory statement on Wikidata: 5 seconds for the
Achaemenid Empire, 14 for France.

## Consequences

- The worker is never held for more than about 3 minutes by the quiz. Every other job runs between slices.
- A refusal is honoured by every job of ours, not only the one that was told, and for as long as the service asked.
- A busy afternoon slows quizzes down; it no longer loses them. About 435 anchors need about 8,000 query-service
  requests a month. The first slice in production got 6 answers before a 429 that asked for a minute's wait; at
  that pace, 48 slices a day (every 30 minutes) would answer about 290 requests a day, barely enough. So the lane
  runs every 10 minutes: 144 slices a day, about 860 answers at that pace, and far more when the service is quiet.
  The gate still holds every slice back while a refusal lasts.
- A quiz may lack a template that the service could not answer. It says which, so a grade can be read with that in
  mind.
- New tables, `QuizQuery` and `BranchQuiz`. Requests no quiz asked for in 60 days are deleted.
- Further work, if the service stays slow: an anchor's own statements (`P35`, `P6`, `P793`, `P112`, `P170`, `P737`,
  `P941`, and its offices `P1906`/`P1313`) can come from one `wbgetentities` call instead of 7 SPARQL queries.

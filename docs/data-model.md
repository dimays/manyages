# The data model

34 tables in seven apps (31 models and 3 many-to-many join tables), plus
Django's own. **Canonical** tables (every one in `timeline` and `evidence`)
accept writes only inside `revisions.revising()`, and each changed row leaves
a Revision (ADR 0006). Everything else is working state. Every enum is a
check constraint; the field-level detail is in each model's `help_text`
(visible in the admin).

## How the pieces connect

```mermaid
erDiagram
    Region ||--o{ Branch : "lane of"
    Entry ||--o| Branch : "is a"
    Entry ||--o| Event : "is a"
    Branch ||--o{ Event : "has"
    Branch ||--o{ BranchLink : "parents / into / origin"
    BranchLink }o--|| Branch : "target"
    Event ||--o{ EventLink : "contact with"
    EventLink }o--|| Branch : ""
    Entry ||--o{ Connection : "source"
    Connection }o--|| Entry : "target"
    Entry ||--o| Location : "where"
    Entry ||--o{ Image : "pictured by"

    Entry ||--o{ Claim : "states"
    Claim ||--o{ Evidence : "backed by"
    Evidence }o--|| Citation : "cites"
    Citation }o--|| Publisher : "published by"

    Publisher ||--o{ Feed : "read through"
    Feed ||--o{ FetchRun : "runs"
    FetchRun ||--o| RunLog : "log"
    Feed ||--o{ Document : "yields"
    Document ||--o{ DocumentVersion : "versions"
    Document ||--o{ DocumentEntity : "mentions"
    DocumentEntity }o--|| Entity : ""
    Branch ||--o{ BranchEntity : "routes"
    BranchEntity }o--|| Entity : ""
    Candidate }o--o{ Document : "from"
    Candidate }o--o{ Entity : "about"
    Candidate }o--o| Event : "possible duplicate of"
    Citation ||--o{ LinkCheck : "re-checked"
    Claim ||--o{ SuggestedSource : "may be supported by"

    Branch ||--o{ BranchMetric : "measured"
    Branch ||--o{ BranchProposal : "proposed change"

    AgentTask }o--o| Entry : "target"
    AgentTask }o--o| Claim : "target"
    AgentTask }o--o| Candidate : "target"
    AgentTask }o--o| BranchProposal : "target"
    Revision }o--o| AgentTask : "made for"
    OpsAction }o--o| Round : "part of"
    Round }o--o| Release : "published"
    AgentTask }o--o| Round : "claimed in"
```

The flow: **feeds** are fetched by deterministic jobs into **documents**;
their **entities** (Wikidata) route them through **branch entities** to
branches and become **candidates**, matched against existing events by trigram
similarity; a candidate becomes a `write_event` **task**; an agent claims it,
writes the **event** and its **claims** and **evidence** through the services
(leaving **revisions** linked to the task); `publish` writes the published
entries to a **release** snapshot, and the site is built from it.

## timeline (canonical)

| Table | What it's for |
|---|---|
| `Region` | The page's lane groups (cosmos, life, humans, global, faiths, culture, mideast, europe, africa, southasia, eastasia, americas, oceania), with their names and order. |
| `Entry` | Anything with an id on the timeline. Holds what branches and events share: `slug` (the legacy `id`, kebab-case, unique across both kinds), `kind`, `status` (draft → review → published, or retracted), `text`, `why` (TL.enrich's "why it matters"; blank = none), and `sort_key` (the snapshot order, which the page uses to break ties: a fractional index, so inserting or removing an entry moves no other until a used-up gap respaces its neighbors in the same order; at most 16 characters in a 255-character column; ADR 0008, ADR 0045). Claims, locations, images and connections point here. |
| `Branch` | A society, polity, lineage, faith, idea or era (multi-table child of Entry): `name`, `region`, `start`/`end` as calendar years (double precision; negative = BCE / years ago; `end` null = continues), `start_when`/`end_when` as written, and derived `*_precision` (billion years … day), `*_approximate` and exact `start_date`/`end_date` for CE days. `origin_note` is TL.origin's note (null = no origin). |
| `Event` | A moment or span on a branch: `branch`, `title`, `y`/`end`, `when`, `imp` (1 landmark, 2 notable, 3 detail), and the same derived date fields. |
| `BranchLink` | A branch's `parent` (split from, grew out of) or `into` (became, merged into) link, in list order. An origin link is a parent link with `origin_position`, `how` (independence, split, successor, merger, conquest, peoples, context, ideas, reaction) and a note. |
| `EventLink` | An event's contact, blending or conflict with another branch (the dashed connector, legacy `link`). The page draws one; the table allows several. |
| `Connection` | TL.enrich's sourced link from one entry to another, with a ≤ 90-char note. |
| `Location` | TL.geo: `scope` (place, region, global, cosmic), lat/lon, `radius_km` (`r`), label, `src` (the page whose coordinates are the place), `scale` for cosmic entries. |
| `PaleoPin` | Where a present-day coordinate lay at a PaleoDEM slice's age (PALEOMAP via the GPlates Web Service), imported from `globe-assets.json`. The site build still reads that file; these rows make the positions queryable. |
| `Image` | TL.image: an openly licensed picture (`src` under `site/images/` or the source's own https URL, size, title, alt, credit, license and its URL, the source page, `sensitive`: blurred on the page until a viewer asks; ADR 0048). Public domain, "No known restrictions", CC0, CC BY or CC BY-SA only; an attribution license needs a credit and a license URL. |

## evidence (canonical)

| Table | What it's for |
|---|---|
| `Publisher` | A cited site by domain (Wikipedia editions are one): reliability `tier` 1–4 (empty = unrated), license, `fetch_policy` (allowed, api_only, browser_only, citation_only, forbidden; ADR 0037), for `api_only` the `api_base` a job may request and whether it needs a key (`api_needs_key`, `api_key_setting`), access notes (the terms verdicts and ratings, with their clauses), and the editorial `standing` (independent, state with `state_of`, limited, unreliable, or empty: ADR 0054) with its `standing_basis`. Starting ratings for known sites: `evidence/publishers.py`. |
| `Citation` | One cited URL (https only, never openstax.org), shared by every claim citing it: canonical URL, title, kind, and the last check (when, HTTP status, content hash, archive URL). |
| `Claim` | An atomic statement about an entry: `field` (as_written, date, title, text, location, origin, why, connection, link, number, actor) and `key`, its `value` as JSON, the computed `status` and `confidence`, and when to re-read it (`recheck_after`, `recheck_reason`, `recheck_requested_at`). Legacy content has one `as_written` claim per entry and `why` / `origin` claims where they exist (the record claims); the splitter adds date, location, number and actor claims as their children (`parent`). See `docs/fact-checking.md`. |
| `Evidence` | A claim ↔ citation pair in cite order: `stance`, an excerpt of ≤ 25 words, `checked_at`, `checked_by` (agent / human / job), `method` (legacy, fetch_match, agent_read, browser_read, human), the title and kind as the entry cites it, what the source says when it differs (`found_value`), and the page's hash when checked (`content_hash`). Only supporting evidence is published. |

## revisions

| Table | What it's for |
|---|---|
| `Revision` | One per changed canonical row, written by the trigger: when, transaction id, actor and its kind, table and primary key, action, the row before and after (JSON), the changed columns, the reason and the task. Append-only. |

## ingest

Working state, not canonical (ADR 0012). The jobs that fill these tables are listed in `ingest/job_defs.py`.

| Table | What it's for |
|---|---|
| `Feed` | Something a job reads on a schedule: publisher, URL, kind (api, rss, sitemap, html), interval, enabled, `config` (`job` names the handler; lookup adapters are feeds with `job: lookup`, for their on/off switch), and conditional-request state (ETag, Last-Modified, cursor). |
| `FetchRun` | One run of a job (`job`), with its feed if it reads one: timings, status (running, ok, partial, failed, stopped: its job archived while it ran, ADR 0041), counts, error (keys masked); what started it (`trigger`: schedule, manual or retry, with `triggered_by`, the OpsAction id `ops_action`, `retry_of` and `attempt`) and when the scheduler found it due (`scheduled_for`; ADR 0032); for a failed run dismissed from the console's Needs attention, `dismissed_at`, `dismissed_by` and the `dismiss_run` OpsAction id `dismiss_action` (ADR 0039). |
| `RunLog` | A FetchRun's log (one row per run, keyed by it): `lines` as `[time, level, logger, message]` at INFO and above, secrets masked, at most 2,000 lines or 200 KB (`line_count` and `dropped` say how many there were and how many were left out); deleted after 30 days (`ingest/runlog.py`, ADR 0031). |
| `Document` | A fetched page or record by canonical URL (latest version): fetch time and status, sha256 content hash (raw bytes in the `raw` object store at `raw/<hash[:2]>/<hash>`, the key `raw_path` holds: ADR 0016), title, published date, language, license, extracted text (for news: a lead of at most 60 words), metadata JSON (wikilinks, revision id, categories, attribution …), `version` and `changed_at`. |
| `DocumentVersion` | Every distinct content hash a document has had, so changed pages are detectable and old versions findable. |
| `Entity` | A Wikidata item (QID unique): label, kind (person, place, polity, org, work, event, concept), coordinates, aliases, its English article, `facts` (P31, P17, P131, P27, dates, ISO code), pageviews, when it was read; for the entities behind new-branch signals, `relations` (P361, P155, P1365, P279, and `is_a`: first-level administrative division or political party, through P31/P279*) and `relations_at` (ADR 0022). |
| `WikiTitle` | English Wikipedia title → QID (redirects followed); an empty QID means no page or no item. The exact-resolution cache. |
| `DocumentEntity` | Which entities a document mentions, with salience and mention count. |
| `BranchEntity` | Which entities belong to a branch, with role and weight: the deterministic routing of new material to branches. Seeded by exact Wikidata matches (`seed_branch_entities`); agents add the rest (`map_branch_entities` tasks). |
| `Candidate` | A proposed timeline item from one or more documents: kind (new_event, update, new_branch_signal), title, date guess and precision, entities, documents, branch scores, possible duplicate event and its trigram similarity, cluster key, priority, status (queued, claimed, accepted, rejected, merged), the entry it became, a stable `source_key` and `details` (what the job read, routing hits, priority parts). |
| `LinkCheck` | One link-health re-check of a citation: method (api, head, get), HTTP status, final URL, content hash, outcome (ok, changed, redirected, dead, error, blocked, skipped), ETag / Last-Modified, archive URL. The citation keeps the latest; this keeps the history. |
| `SuggestedSource` | A lookup adapter's hit for a claim or a candidate (adapter, URL, title, ≤ 25-word snippet, score): a suggestion for an agent, never evidence; status suggested / accepted / rejected. |
| `PrefetchedPage` | A page the `prefetch_sources` job read for evidence packs (ADR 0036), by canonical URL (unique): the URL as fetched and after redirects, `host`, publisher, status (stored, unreadable with `reason` and `detail`, purged), HTTP status, `via` (empty for the page itself, or the official API whose record is stored: openalex, crossref, loc, smithsonian, europeana), `fetched_at` and `checked_at`, ETag / Last-Modified, content type, the raw bytes' and clean text's sha256 and their keys in the `raw` store (`pages/raw/…`, `pages/text/…`; emptied when purged), word count, title, language, `retain_until` and `purged_at`. The text itself is never in the database. A host's rows are its fetch health. Task payloads name a row by `doc_id`. |
| `UnratedLookup` | A domain agents asked `GET /api/agent/policy?url=` about and were refused as unrated (ADR 0045): `domain` (unique, the host without www.), `lookups` (a count), `first_seen`, `last_seen`, `example_url` (the latest) and `last_actor`. Written only by `agentapi.policy.record_unrated`, never for allowed or rated answers; read by `manage.py unrated_domains` and the console's Work page. Not canonical. |
| `ImageSearch` | The `image_search` job's pacing for one entry (ADR 0048): attempts (at most 3), last and next attempt (14, then 42 days apart), the outcome (attached, review, none, error), a note and the last ten attempts. |
| `ImageCandidate` | A picture found for an entry, by reference (ADR 0048): kind (picture, or flag: an attached picture's sensitive flag to confirm), status (review, alternate, attached, denied, superseded), source and its id, file page, image and thumbnail URLs and sizes, title, alt, creator, credit, license and its URL, the match score and its signals, `sensitive` and its signals, the checks (license, AI rules, categories), the thumbnailing relied on, the `Image` made, the owner's backlog mark and decision. Unique per entry, kind, source and id: a denied picture is never proposed again. |
| `JobState` | A job's bookmark between runs (the second-source walk, the terms verdicts applied, the active content wave and the last `gap_waves` run), and the paused jobs ("paused_jobs"). |

## work

| Table | What it's for |
|---|---|
| `AgentTask` | The queue: kind (write_event, verify_claim, enrich, audit, review_branch_proposal, recheck_citation, map_branch_entities, fill_gap), target (entry, claim, candidate, proposal or a free reference), payload, priority, status, `dedupe_key` (one open task per kind and key), the lease (`claimed_by`, `claimed_at`, `lease_until`, attempts of `max_attempts`), result, error, who created it, and the `round` whose role agent last claimed it (ADR 0040). |
| `Round` | One agent round (ADR 0035): when it started and finished, its trigger (schedule or manual), status (running, reviewing, release_ready, published, held, finished, failed, skipped), who started it, the planned mix, the agents, tasks per kind, drafts, review verdicts, the edit file's op counts, the release it published, a summary, notes, a history of every change and an idempotency key. Not canonical; its edits and release calls are `OpsAction` rows linked to it. The round settings (paused, skip the next, the size, held drafts sent on) are the `JobState` row `agent_rounds`. |

## agentapi

| Table | What it's for |
|---|---|
| `AgentToken` | An agent's API token (ADR 0017): its name (it acts as `agent:<name>`), the token's sha256 and first characters (the token itself is shown once), the task kinds it may claim (`scopes`, `*` for all), who made it, last use, revocation, and the rate limit's one-minute window. Not canonical. |

## governance

| Table | What it's for |
|---|---|
| `BranchMetric` | `manage.py branches metrics`'s snapshot of a branch's shape (events, span, windows, density against peers, gaps, phases, links, geographic clusters, structure; JSON, see `docs/branch-rules.md`), stored when it changes, with the metrics version. |
| `BranchProposal` | A rule's proposed split, merge, new branch or ending (`rule_id` such as `SPLIT-PLACE-v1`), with what it saw (`evidence`), the change (`payload`: its key, strength, operations and the fields an agent must write), and the decision (status proposed → accepted (an agent's operations stored in `payload.accepted`, for the owner to apply) → applied, or rejected / withdrawn; by whom, when, note). `branches apply` runs the operations through the timeline's services and records the transaction in `payload.applied`; `branches revert` undoes it from the Revisions. |

## publish

| Table | What it's for |
|---|---|
| `Release` | One `manage.py publish`: version (`YYYY.MM.DD.N`), who, the content's sha256 and the page hash (the page's inputs, ADR 0029; with it the release's identity), the snapshot's key in the `releases` object store (`releases/<version>/content.json`), counts (with `single_source_events`), and the last Revision it includes. Which release readers get is `releases/latest.json` in the store, not a row (ADR 0019). |

## opsconsole

| Table | What it's for |
|---|---|
| `OpsAction` | One action taken from the operations console (ADR 0028), or one of a round's operations over the agent API (ADR 0035: an edit file checked or applied, a release checked or published): kind, target, parameters, reason (required), who (`human:<username>`, or `agent:<name>` for the API), a unique idempotency key, where it runs (the request, the worker, or `api`), the round it belongs to, status (pending → running → done / failed / cancelled), what the confirmation showed, output, result, error and times. Working state's audit: none of these actions writes a canonical row. Carries the `ops_operator` permission. |

## The snapshot

`releases/<version>/content.json` (in the object store; mirrored to
`var/releases/` for the site build) is `{"branches": […], "events": […]}` in
the canonical shape of `site/canonical.mjs` (ADR 0007), exactly what the page
inlines apart from its build date; beside it `manifest.json` has the version,
hash and counts, `changes.json` / `changes.md` the change report and
`timeline.html` the page built from it. The mapping from rows:

| Snapshot | From |
|---|---|
| `id`, `text`, `why` | `Entry.slug`, `text`, `why` (why, connections and whyCites only when `why` is set) |
| branch `name`, `region`, `start`, `end`, `startWhen`, `endWhen` | `Branch` (whole numbers written as ints) |
| `parents`, `into` | `BranchLink` by relation, in `position` order, published targets only |
| `origin` | `Branch.origin_note`, origin links in `origin_position` order, and the `origin` claim's citations |
| event `branch`, `y`, `end`, `when`, `title`, `imp` | `Event` |
| `link` | the first `EventLink` |
| `cites`, `whyCites` | the `as_written` / `why` claim's supporting evidence in order: `cited_title`, the citation's URL, `cited_kind` |
| `geo` | `Location` (`radius_km` → `r`) |
| `images` | `Image` in order (`width`/`height` → `w`/`h`, `license_url` → `licenseUrl`; `alt`, `licenseUrl` and `sensitive` only when set) |
| `connections` | `Connection` in order |
| event `singleSource` | `true` when the supporting evidence on the record claim and its atomic parts comes from one independent witness; absent otherwise (derived at publish time, additive: ADR 0018) |

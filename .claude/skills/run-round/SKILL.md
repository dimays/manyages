---
name: run-round
description: Run one agent round of the ManyAges platform end to end through the agent API — the daily cloud routine's job, or a round started by hand. Check the round settings first (paused, skipped), read the queue, plan the mix by value and budget, start role agents with the task skills (fill-gaps, map-branch-entities, drain-write-events, verify-claims), then independent reviewers who read every cited page and write an edit file, check and apply it, run the release gates and publish when everything passes, record the round, and post a short summary. Use when asked to run a round, run the daily round, or when the scheduled routine starts.
---

# Run an agent round

A round is one session of agents on the work queue: role agents draft, independent reviewers check every draft
against the pages it cites, the reviewers' edit file is applied in one transaction, and a release is published
when the review approved something and every release gate passes (the owner's policy: ADR 0035). The daily cloud
routine runs this skill on a schedule; the owner can run it by hand the same way (`trigger: manual`). Everything
goes through the agent API: you hold tokens, never database credentials, and you never need a shell on the host.

Read `AGENTS.md` (rules 4, 5, 6, 11, 13) and `site/SCHEMA.md` ("Event", "Style", "Citation rules") first. The
role skills are `.claude/skills/fill-gaps`, `map-branch-entities`, `drain-write-events` and `verify-claims`: the
agents you start follow them, so read them too.

## 0. The environment

The routine's environment holds these variables (the owner stores the tokens as secrets; see
`docs/manual/daily-round.md`). **Never print, echo, log or write a token anywhere**, not even in a brief to a
subagent: pass the role's or the variable's *name*.

| Variable | What | Scope |
|---|---|---|
| `MANYAGES_API` | `https://data.manyages.com/api/agent` | |
| `INGEST_USER_AGENT` | The project's honest User-Agent, for every page fetched by script | |
| `MANYAGES_TOKEN_ROUND` | records the round (`POST rounds`, `PATCH rounds/<id>`) | `round` |
| `MANYAGES_TOKEN_WRITER` | the writers | `write_event` |
| `MANYAGES_TOKEN_FILLER` | the gap fillers | `fill_gap` |
| `MANYAGES_TOKEN_VERIFIER` | the verifiers | `verify_claim` |
| `MANYAGES_TOKEN_MAPPER` | the mappers | `map_branch_entities` |
| `MANYAGES_TOKEN_REVIEWER` | the reviewers' edit file (`edits/check`, `edits/apply`) | `review` |
| `MANYAGES_TOKEN_PUBLISHER` | the release (`releases/check`, `releases/publish`) | `publish` |

`api <ROLE>` calls the API with the role's token, `MANYAGES_TOKEN_<ROLE>`, read by the variable's name and never
printed; an empty variable counts as missing.

```bash
api() { local tok="MANYAGES_TOKEN_$1"; [ -n "${!tok:-}" ] || { echo "no token for $1" >&2; return 1; }; shift
  curl -sS -H "Authorization: Bearer ${!tok}" -H "Content-Type: application/json" "$@"; }
for r in ROUND WRITER FILLER VERIFIER MAPPER REVIEWER PUBLISHER; do v="MANYAGES_TOKEN_$r"; [ -n "${!v:-}" ] || echo "missing: $r"; done
api ROUND "$MANYAGES_API/"     # who you are and your scopes (check each token once)
```

A role whose token is missing is left out of the plan; say so in the summary. If the round or reviewer token is
missing, stop before any agent starts: a round that can't be reviewed or recorded must not draft.

## 1. Preflight: the settings first

Before anything else, read the round settings. The console's operators pause rounds, skip the next one, set the
round size and send held drafts to the next review; the routine obeys them.

```bash
api ROUND "$MANYAGES_API/rounds/settings"
```

- **`paused` is set** and this is the scheduled routine: stop now. Print one line ("Rounds are paused by <by>:
  <reason>; nothing done") and end the session. Start no agent and record nothing. (A round started by hand may
  still run.)
- Otherwise note `size` (agents per role, tasks per agent), `drafts_per_reviewer` and `skip_next`. A skipped round
  is recorded by `POST rounds` in step 3, which then answers `"proceed": false`.

## 2. Plan the mix

```bash
api ROUND "$MANYAGES_API/queue"
```

`kinds` lists each task kind: `claimable` (what a claim is offered now), `deferred_until` (released for a later
time) and `needs_person` (waiting for the owner or a browser), which add up to `waiting`; `in_progress`, `stuck`,
`priorities` (max, median, min), the top five claimable, `done_7d`, `cap` (today's tasks made against the daily cap) and `role`. `review` has the drafts in review
and the `held` ones; `round.next_round_takes` is what the size allows per kind.

Plan by value, then budget:

1. **Gaps first** (`fill_gap`, fillers): the content waves' missing history, the platform's main goal now.
2. **`map_branch_entities`** (mappers): cheap, and each one routes future stories to a branch.
3. **`write_event`** (writers): current events, highest priority first.
4. **`verify_claim`** (verifiers): second sources and rechecks.

For each role: agents = `size.agents[role]`, each taking up to `size.tasks_per_agent[role]` tasks, never more
than are `claimable` (`next_round_takes`; never plan from `waiting`). Leave out a role with nothing claimable. Leave out `stuck` tasks: their leases
lapse and the queue offers them again.

**Stop early when the plan's usage is low.** If the whole plan is fewer than 3 tasks and no held draft was sent on
(`carry_over`), a round costs more than it yields: record it (step 3) and finish it at once with status
`finished` and the summary "Nothing worth a round: <counts>". Also keep the session's own budget in mind: if you
are near your usage limit, start fewer agents, and never start a reviewer you can't let finish.

## 3. Record the round

```bash
api ROUND -X POST "$MANYAGES_API/rounds" -H "Idempotency-Key: round-$(date -u +%Y-%m-%d)-schedule" -d '{
  "trigger": "schedule",
  "plan": {"mix": {"fill_gap": 6, "map_branch_entities": 4, "write_event": 8, "verify_claim": 8},
           "roles": {"filler": 2, "mapper": 1, "writer": 2, "verifier": 1}, "why": "gaps first; 31 write_event waiting"},
  "agents": [{"name": "round-filler", "role": "filler"}, {"name": "round-writer", "role": "writer"}]}'
```

Use `"trigger": "manual"` (and a key like `round-<date>-manual-<n>`) for a round started by hand. The key makes a
retried routine on the same day get the same round back (`"replayed": true`), never a second one.

- `201` with `"proceed": true`: go on. Keep `round.id`. `carry_over` lists held drafts an operator sent to this
  review: add them to the review in step 5.
- `200` with `"proceed": false`: the round was skipped (`why` says by whom). Post that and stop.
- `409` with `"paused": true`: stop as in step 1. `409` with `"busy": true`: another round is open; post that and
  stop (an open round older than 12 hours is closed as failed by the next start).

Then `PATCH rounds/<id>` with `{"status": "running"}`.

## 4. Role agents

Start the role agents as subagents, in parallel, one per agent in the plan. Brief each one with:

- its role, its skill (`fill-gaps`, `map-branch-entities`, `drain-write-events` or `verify-claims`) and the round id;
- its token's **role**, which it puts in place for the skill by the variable's name:
  `export MANYAGES_API_TOKEN="$MANYAGES_TOKEN_WRITER"` (never the value);
- how many tasks to take (`tasks_per_agent`), one at a time: claim, work, complete; stop when the count is reached
  or a claim returns `{"task": null}` (retry once; if the plan is unmet, stop and report it as a fault, step 8);
- **extend the lease** (`POST tasks/<id>/extend -d '{"minutes": 30}'`) whenever one task passes about 20
  minutes, and again every 20 minutes;
- the fetching rules below (`GET policy?url=` before every scripted fetch, and no fetch unless `may_fetch`; honest
  User-Agent; no browser for source pages, in-app or Claude in Chrome; never force a site);
- the browser-only rule (no agent reads a `browser_only` page, with any tool; see below);
- **the evidence pack first** (each task skill's "The evidence pack: read it first"): passages and `GET
  documents/<doc_id>`, excerpts copied from the stored text (`complete` refuses one that isn't on a stored page);
  `browser_only` pages are read by a person, never by an agent (ADR 0046): the owner's review queue gets them;
- to release a task it can't do without a page only a person may read with `{"needs": "browser", "reason":
  "<url>: <why>"}` (it goes to the owner's review queue, and no agent is offered it again until the owner decides),
  never to release and re-claim it in a loop, and to finish by
  releasing (`POST tasks/<id>/release -d '{"reason": "…"}'`) any task it holds and can't finish, and to report:
  task ids claimed, completed, failed and released per kind; every `needs` release, with its task id, kind, URL and
  why; every slug it drafted (`result.entry`, `result.entries`); and the sources that refused it.

When every agent has reported, `PATCH rounds/<id>`:

```json
{"status": "reviewing", "agents": [{"name": "round-writer", "role": "writer", "kinds": ["write_event"], "claimed": 4, "completed": 3, "failed": 1, "released": 0}],
 "tasks": {"write_event": {"claimed": 8, "completed": 6, "failed": 1, "released": 1}}, "drafts": ["n92-sn-…", "ga10-…"]}
```

The API links every task a role token claims while the round is open to the round, and `GET rounds/<id>` counts
them per kind in `tasks` (planned, claimed, in progress, done, failed, released): the console's progress bars come
from it, so the role agents must use the role tokens, never another. Still send your own counts as above; the round
keeps them as `tasks_reported`.

If no agent drafted anything and nothing was carried over, finish the round (`{"status": "finished", "finish":
true, "summary": …}`) and post the summary: there is nothing to review or publish.

## 5. Independent review

The drafts to review are this round's `drafts` plus `carry_over`. Split them into batches of at most
`drafts_per_reviewer` (40) and start one reviewer subagent per batch, **fresh** (never an agent that wrote in this
round), with the reviewer token's role (`REVIEWER`) and the helpers above. A reviewer reads only (`GET entries/<slug>`, `claims/<id>`,
`branches/<slug>`, `search`, and the stored pages: `GET documents?url=<cited URL>` gives the text of a stored page
that a draft in review cites, and `POST evidence/check-excerpt -d '{"url": …, "excerpt": …}'` checks an excerpt
against it), writes nothing through the API, and returns:

- a verdict per draft: **APPROVE**, **APPROVE WITH EDITS**, **HOLD** or **REJECT**, each with one or two lines why;
- the edit-file ops for its batch (`timeline/edits.py`; the shape `manage.py apply_edits` takes), each with a
  `reason` that starts "Round #<id> review (<date>) §<n>: <VERDICT>; …". Per entry: the `edit` and `add_evidence`
  ops first, then `approve` ("edits applied above") or `reject`. A HOLD has no `approve`: the draft stays in review
  (and, with an edit, it is "held" and can be sent to the next review). Never `"status": "published"` on an
  `add_event` or `add_branch`: over the API an added entry lands in review, for the next round;
- the sources it could only partly read, or could not read.

**Rewrite edits** (ADR 0051). Completeness rewrites (`fill_gap` tasks whose `gap.kind` is `quiz`) may propose edits
of existing events instead of new drafts: the task's result lists them as `rewrite_edits`, and `GET
rewrite-edits` (reviewer token) lists every one waiting. Give them to a reviewer with the drafts. The reviewer reads
each added cite like any draft's, checks that every existing fact and cite stays unless a source contradicts it,
and either accepts the edit **exactly as proposed** with its `accept_op` (an `edit` op naming `rewrite_edit`) or
declines it with `{"op": "reject", "entry": <slug>, "rewrite_edit": <id>, "reason": …}` (this never retracts the
event). Never adjust a proposed edit: decline it and say why. An edit that only adds text and cites is applied by
the edit file; one marked `holds_for_owner` (it changes or removes existing text) is not applied even when accepted:
it waits on the owner's Review page. List both counts in the summary.

Brief every reviewer with the fetching rules and the hard-won rules below, in full (`GET policy?url=` before
every scripted fetch: a reviewer never reads by script a page the policy refuses). A reviewer must **read every
cited page itself**: a draft whose excerpt it could not check against the page is not approved. A stored page (ADR 0036) counts as read
from `GET documents?url=`: the reviewer reads the text there, judges the stance from it and checks each excerpt
with `evidence/check-excerpt`; it never reads a `browser_only` page itself: a draft whose only support besides
Wikipedia is one is a HOLD, and goes to the owner's review queue (ADR 0046). `edits/check`
refuses an excerpt that isn't on a stored page, naming the closest passage, so a reviewer's `add_evidence` and
`add_cites` excerpts are copied from the stored text too.

## 6. Check and apply the edit file

Merge the reviewers' ops into one list, in draft order, and save it (in the session's scratch space or `/tmp`,
never in the repository: the routine changes, commits and pushes no file) as `<date>-round-<id>.edits.json`.

```bash
api REVIEWER -X POST "$MANYAGES_API/edits/check" -d @check.json
#   check.json: {"ops": [...], "name": "2026-11-28-round-12.edits.json", "round": 12}
```

`200` with `"valid": true` gives `check` (its id), the counts and each op's diff: read the diff, and make sure it
does what the verdicts say. `422` lists every problem (the same checks as `manage.py apply_edits`: shapes, the
SCHEMA limits, https, never openstax.org; plus: a reviewer never approves an entry it wrote, and nothing is added
straight to `published`). Fix the ops of the draft at fault; if a draft's ops can't be fixed, drop its `approve`
(it becomes a HOLD) and say so. Check again, at most three times in all.

```bash
api REVIEWER -X POST "$MANYAGES_API/edits/apply" -H "Idempotency-Key: round-12-apply-1" -d @apply.json
#   apply.json: the same ops, name and round, plus "check": <its id> and "reason": "Round #12 review: 9 approved, 2 held, 1 rejected"
```

It applies everything in one transaction as `agent:<reviewer token's name>` (every Revision names the round's
file), or nothing (`422` with the problems). A retry with the same key returns the same answer. Then `PATCH
rounds/<id>` with `{"verdicts": {"approve": 7, "approve_with_edits": 2, "hold": 2, "reject": 1}}`.

## 7. Release: only when everything passes

Publish only if the applied file approved or rejected at least one entry (else there is nothing new for readers):

```bash
api PUBLISHER -X POST "$MANYAGES_API/releases/check" -d '{"round": 12}'
```

- `200` with `"passed": true` and `unchanged_since` null: publish within 30 minutes of the check.
- `422`: a gate failed (`problems` per gate: deterministic, build, contested). Do not publish. `PATCH rounds/<id>`
  with `{"status": "held", "notes": "<the problems>"}` for the owner, and post that.

```bash
api PUBLISHER -X POST "$MANYAGES_API/releases/publish" -H "Idempotency-Key: round-12-publish" \
  -d '{"check": <check id>, "round": 12, "reason": "Round #12: 9 drafts approved by independent review; every release gate passed"}'
```

It re-checks that the content and the page still hash as checked, takes the single-publish lock (a `409` with
`"retryable": true` means a publish or rollback is running: wait a minute and send the same request once more),
writes the release and moves `latest`; the round becomes `published`. Held and rejected drafts never publish: a
release carries only `published` entries.

## 8. Finish and post the summary

`PATCH rounds/<id>` with `{"summary": "…", "finish": true}` (after a publish that is all it takes: the round is
already `published`, and only its summary and notes change) and, unless publish already set it, a final
`status`: `finished` (nothing to publish), `held` (something needs the owner) or `failed`. Then post the summary as
the session's last message, at most ten lines (leave out Faults when there are none):

```
Round #12 (scheduled, 2026-11-28): published 2026.11.28.1.
New events published: 7 (the ids; the `approve` ops of new events in the release).
Faults: write_event claims returned null after 2 of 4 planned (retried once).
Tasks: fill_gap 6/6, map_branch_entities 4/4, write_event 6/8 (1 failed, 1 released), verify_claim 8/8.
Drafts 11 → approve 7, approve with edits 2, hold 2, reject 1 (duplicate of …).
Edit file: 31 ops (edit 9, add_evidence 12, approve 9, reject 1); 64 revisions.
Held: <slugs and why>. Unreadable sources: <hosts>.
Needs the owner: #426 verify_claim needs browser (https://www.un.org/…: browser_only); #431 …
Review: 5 items wait for the owner at https://data.<host>/ops/review/
```

The **Needs the owner** line lists every release the role agents (and reviewers) made with `needs`, as they
reported them: task id, kind, `browser` or `owner`, and the reason. Leave the line out when there were none. No
agent is offered those tasks again until the owner decides: the verify_claim, fill_gap and write_event ones wait in
the console's **Review** page (ADR 0046), where the owner opens each source in their own browser and approves,
denies or defers it; the others in Work → kind, tab Deferred.

The **Review** line gives `owner_review.waiting` from `GET queue` (read it again at the end) and the page's address:
the agent API's host with `owner_review.path` (`/ops/review/`). It counts what waits for the owner: the `needs`
releases above and the drafts held only for a person's read. Leave it out when the count is 0.

## Fetching: honest, one tab, never forced

- **Ask the policy before every fetch** (ADR 0042). Before any WebFetch or `curl` of a source page, every agent
  and every reviewer calls `api <ROLE> -G "$MANYAGES_API/policy" --data-urlencode "url=<the page>"` and
  fetches only when `may_fetch` is true, `crawl_delay` seconds apart per host. `citation_only`, `browser_only`,
  `never_fetch`, `ai_blocked`, `robots`, `blocked`, `unrated`, `forbidden`, and `api_only` outside its `api_base`
  are never read by script (in the rounds of November 27 a writer read nbcnews.com, `citation_only` with a
  robots.txt that names Claude's crawlers, and fillers touched un.org). Use another source instead (Wikipedia's
  references often lead to a readable one), never cite the page unread, and when a task can't be done without it,
  release the task with `{"needs": "browser", "reason": "<url>: <why>"}`.
- **Never disguise the client.** Every page fetched by script sends `curl -sS -A "$INGEST_USER_AGENT" <url>`. No
  spoofed browser User-Agent, no header tricks, no proxies, mirrors or caches to get round a site that refuses
  automated reads (two round-4 agents tried a spoofed User-Agent; the safety checks blocked them). If a site
  refuses, use another reputable source, or hold or reject the draft.
- **No browser for source pages**, in a desktop round or a cloud one (ADR 0046): no agent and no reviewer opens the
  in-app browser or Claude in Chrome to read a source. A page only a browser may read is the owner's, on the
  console's Review page.
- **Paid and blocked wires are common for news**: Reuters (401), AFP (access denied), CNN (451). A `write_event`
  with no two readable independent sources is completed `rejected` with a note, or failed with
  `{"retry": false}`; never forced.

## Browser-only pages: the owner's, in every round

The `browser_only` publishers (Britannica, the BBC, the Guardian, NPR, AP, Al Jazeera, un.org, nobelprize.org …, the
payload's `fetch_policy`) are read by a person in their own browser, never by an agent (ADR 0046). A cloud session
has no browser, and a desktop session's in-app browser or Claude in Chrome doesn't count either. So in every round:

- **Never fetch a page `GET policy` refuses by script** (`browser_only`, `citation_only` and the rest): not with
  curl, not with a fetch tool, not through a mirror or an archive copy of it, and not by driving the VM's headless
  Chrome (that is a script too), and not with an in-app browser or Claude in Chrome. The source policy forbids it
  (AGENTS.md rules 6 and 13). `browser_read: true` means a person's browser, which no round has.
- **Prefer other reputable sources** that scripts may read: official sites, national archives, universities and
  museums, peer-reviewed papers, reputable outlets that allow automated reads.
- **Hand `browser_only` reads to the owner's review queue** (ADR 0046): a `browser_only` page is read by a
  person, never by an agent. Hold a draft whose only support besides Wikipedia is such a page (a reviewer can't
  check it either): it appears in the console's Review page by itself, and no later round carries it over. A task
  (not a draft) that can't be done without such a page is released with `"needs": "browser"`; it waits in the Review
  page, and the summary's "Needs the owner" and "Review" lines name it (procedure 19). A task's `unreadable` list names
  those sources (reasons `browser_only`, `citation_only`, `ai_blocked`); its `evidence_pack` holds the ones a cloud round can read and check.
- **Use the evidence packs.** In a cloud round they are most of what can be read: the stored pages, their
  passages, `GET documents/<doc_id>` and `evidence/check-excerpt`.

## Hard-won rules from the review rounds

The review write-ups of rounds 1 to 4 (November 2026) found the same faults again and again. Every agent and every
reviewer applies these:

- **Excerpts are verbatim.** Copy the sentence from the page's own text, character for character: curly
  apostrophes and quotes, dashes, accents, no stray spaces. Never from a fetch tool's summary, whose "quotes" are
  paraphrased. At most 25 words. Reviewers check each excerpt against the page "character by character rather
  than against a fetch summary"; a wrong one is re-recorded with `add_evidence` (method `agent_read`).
- **Read every page you cite.** A 403, 404, a bot check or a PDF that won't decode is not read: don't cite it.
  Behind a paywall or registration wall, cite only what the lead says.
- **Support means the page states it.** A phrase no source states is cut ("Britain's key Indian Ocean base"). A
  page that supports only the background or another fact is `partial`, not `supports`.
- **Two sources for elections, wars and named living people**: two independent reputable publishers. Two pages of
  one publisher count once, and so does a wire story reprinted elsewhere ("The Guardian page is Reuters").
- **Standing (ADR 0054).** Every source has a `standing` (in `sources`, evidence and `GET policy`). Only Wikipedia and `independent` publishers (or ones not yet rated: `""`) may be the source an entry rests on. A `state` outlet (state-owned, or government-funded to present a government's view: VOA, RFE/RL, Ukrinform, TASS …) or a `limited` one (slanted, advocacy, aggregator, not assessed) may add detail and corroborate, but never stands alone, and all `state` outlets of one government count as one source. Attribute what they say ("according to Russia's state news agency TASS") and never let them set the framing. `unreliable` sources are not evidence: don't cite them. Reviewers: a draft resting on Wikipedia plus only state or limited
  outlets fails the publishing rule; one whose framing comes from a state outlet is rewritten neutrally or cut.
- **No Wikipedia-only publication** beyond the publishing rule: every draft has at least one non-Wikipedia source
  that supports it; a claim on Wikipedia alone gets a second source or is cut; text never says "according to
  Wikipedia". The publishing rule (ADR 0010) refuses an event without a non-Wikipedia source after 14 days.
- **Replace weak publishers** (machine-translated sites, misspelled names) and flag weak but usable ones (unrated
  blogs, opinion pieces, advocacy sites, "topic hub" pages with an AI summary). https only.
- **Duplicates: search before you decide.** `GET search?q=<each key word>&kind=event`, on the draft's branch,
  its parents, its neighbors and the branches it links to. A duplicate can hide in another event's *text*, or on
  another branch under a mirrored slug. On a duplicate: reject the draft, add its branch as a link on the existing
  event, and move any useful evidence there. Related but distinct events are kept and connected.
- **Attribution and neutral tone.** Attribute judgments to whoever made them ("according to HRW"); give the denial
  or the other account; present suspicion as suspicion; use a law's own terms; leave out contestable labels; no
  wording that dates itself ("for over a month"); double quotation marks.
- **Sources that disagree**: don't pick one. Record the `conflicts` evidence, edit the text to state both, then
  `resolve_conflict` for that URL. Different counts that measure different things are not errors: say what each
  counts.
- **Dates.** `y = year + (day of year − 1) / days in year`, rounded UP to three decimals (never to nearest: June 26, 1945 is 1945.483, since the day starts at
  1945.48219) so it falls on the right day; check `end` the same way (the most common edit of every round). A year-only span is `1955.0`–`1956.0`;
  never invent a month; `when` names the date the event marks and says when sources differ.
- **Limits.** Title ≤ 60 characters, text ≤ 240, excerpt ≤ 25 words; reviewers give the lengths of every new
  title and text.
- **Ids and placement.** The branch's existing id prefix (plus an ISO code where the prefix covers many
  countries). An event sits on the branch of the state that acted and links to the branch where it happened. Every
  linked branch must exist (`GET branches/<slug>` returns 200). Coordinates within 30 km of the `src` page's.

## When things go wrong

- `429`: wait `retry_after` seconds, then go on. `409` with `"retryable": true` (a task completed while another
  agent wrote, or the publish lock): send the same request again once.
- An agent stops without reporting: its leases lapse and the queue offers the tasks again; note it in the summary.
- The session must end early: tell each agent to release what it holds, `PATCH rounds/<id>` with
  `{"status": "failed", "finish": true, "notes": "…"}`, and post why. Never leave the round open.

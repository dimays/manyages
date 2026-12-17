# 0057 — Parked tasks settle themselves after a grace period, by the conservative outcome

**Status:** proposed (December 2026); amends [0046](0046-the-owners-review-queue.md) (a task that waits for a person no longer waits forever: after `SETTLE_PARKED_AFTER_DAYS` nobody decided, a job closes it, writing nothing) and [0042](0042-deferred-releases-and-the-fetch-policy-endpoint.md) (a `needs` release ends in a decision or a settlement)

## Context

Agents release a task with `needs: browser` when its only useful source is a page only a person may read (ADR 0042),
and the task waits on the owner's Review page (ADR 0046) until the owner decides. On the live system 481 items wait
there, and each round adds more: in the latest round 12 of 24 `verify_claim` tasks ended in a `needs` release. The
owner wants the platform to run without emptying that page by hand. The standards must stay: no agent reads a
`browser_only` page, and nothing is published or corroborated without evidence.

Parked tasks also cost the agents: the sweep counts its open `verify_claim` tasks against `max_open_tasks` (500), and
a parked task is open, so a full Review page holds back new verify work. And a task whose every page needs a person
is offered to an agent that can only release it again.

## Decision

**A daily job, `settle_parked`** (`work/settle.py`, registered in `ingest/job_defs.py` with the tag `maintenance`,
before `link_health`, `facts_sweep`, `second_source` and `gap_waves`, which read what it closed). It settles the
tasks the Review page lists (`verify_claim` with `needs` browser or owner; `fill_gap` and `write_event` with `needs`
browser) that nobody decided within `SETTLE_PARKED_AFTER_DAYS` (default 7) of their release, oldest release first, at
most `SETTLE_PARKED_PER_RUN` (default 100) a run. `SETTLE_PARKED_AFTER_DAYS=0` turns it off. Each outcome is the
conservative one, and none writes a canonical row:

| Kind | Settled as | Why it doesn't come straight back |
|---|---|---|
| `verify_claim` | cancelled, without evidence: the claim keeps the status its evidence gives it (single source, stale, contested) | the sweep and `second_source` skip the claim (below) |
| `fill_gap` | failed: "tried, retry later" | `gap_waves` and `completeness_rewrites` leave a window whose last task failed alone for `retry_after_days["failed"]` (30), then offer it again, when other sources may be readable (`governance/waves.py` `suppressed`, unchanged) |
| `write_event` | cancelled as not sourceable; the story's open candidates are rejected (`decided_by` `job:settle_parked`) | `process` clusters only open candidates; a new candidate for the story can still make a new task |

**What it never settles, and why:**

- **The backlog.** Defer is the owner's explicit decision (ADR 0046): the task stays where the owner put it.
- **A task the owner handed back with a lead** (`payload["owner_read"]`). The owner decided it should go back to the
  agents; if they park it again, it is the owner's to follow up, so the job leaves it on the page.
- **A task anyone holds.** Only queued tasks settle, so a person's lease from the Review page (live or lapsed) or an
  agent's claim is never touched. Each task is re-checked under its row lock before it settles, so a decision made
  between the listing and the settlement wins.
- **`needs: owner` on other kinds** (`write_event`, `review_branch_proposal`, `map_branch_entities`): they are not on
  the Review page and wait in Work as before. A `verify_claim` with `needs: owner` does settle: closing it writes no
  evidence and changes no status, so a contested claim stays contested and unpublishable until its text says the
  sources differ; the agent's question stays in the task's notes, and a requeue brings it back.
- **Held drafts.** A draft in review is an agent's finished work, held only because its source needs a person's read.
  Approving it would publish without that read; retracting it loses the work, and a retraction can't be undone from
  the console. Leaving it costs nothing on the public page (a draft is never in a release). It stays for the owner.
- **Pictures and rewrite edits.** Attaching a picture or applying a rewrite changes published content; denying one
  refuses it for good (a picture) or throws away a reviewer's accepted work (a rewrite). They stay for the owner.

**Audit.** A job can't write an `OpsAction` (the table takes people and agents only), so the job's record is the
job's own: the run's `FetchRun` (its counts, its log), a note on each task (`error`: `job:settle_parked: settled
after N days parked …: <what>. Requeue it from the console to undo.`), `result["settled"]` (by, at, the grace period,
when it was parked, the need and the agent that raised it, the run, and for a claim the pages an agent could read at
that moment), and the last run's summary in `JobState` `settle_parked`. The candidates it rejects name it in
`decided_by`. No canonical row changes, so there is no Revision to write; if a future outcome writes one, it goes
through `revising("job:settle_parked", …)`.

**Undo.** A requeue from the console (Work → kind, tab Cancelled or Failed) takes a settled task back, like any
cancelled or failed task: the need is cleared and the agents are offered it, the settlement's mark goes, and a
`write_event`'s candidates that the job rejected are open again (`settle.reopen`).

**What arrived while the task was parked** was offered to no agent, so settling doesn't count it as tried. A source
suggested for the claim since the release isn't in `result["settled"]["readable"]`, so the next sweep queues the claim
again with it; a candidate that joined the story since stays open, and `process` may make a new task from it. A task
the owner brings back from the backlog gets a new grace period (`needs.restored_at`). In its round's record a settled
task counts as released, which is what its agent did, not as failed.

**No next-day task for the same claim.** `work.settle.held_back` tells the sweep (`evidence/sweep.py` `queue_tasks`)
and `second_source` to skip a claim whose last `verify_claim` task this job settled fewer than `RETRY_DAYS` (60) ago,
unless something changed: the sweep's reason for it is different (a dead link or a conflict instead of a scheduled
recheck), or a page an agent may read (`GET policy`'s `may_fetch`) is among the claim's citations and open suggestions
and was not when it settled: a new `SuggestedSource` from a readable publisher, a new citation, or a publisher rated
or opened up since. `second_source` matches any reason: its suggestions are its only lead. The sweep counts the claims
it skips as `held_settled`.

**Workable tasks first.** A `verify_claim` task whose work is re-reading its cited pages (reasons `conflict`,
`dead_link`, `content_changed`, `value_changed`, `scheduled`) when none of the pages it points at (its own and its
record's citations, the open suggestions) is one an agent may read gets `payload["leads"] = "person_only"` and drops
`person_only_drop` (40, `evidence/policy.py`) in priority, so the agents' queue offers the tasks they can do first. A
`no_second_source` task is never held back this way: finding a new source is its work, and an agent can search. The
tasks are still queued (an agent may find a replacement source, and the owner's filter on the Review page lists
them); this only orders them.

**What the owner sees.** The Review page says, under its tabs, "N items settle by themselves within D days" (D is the
youngest item's grace left, stretched by the cap), with a link here; `manage.py digest` has a "Parked tasks" section
with the same numbers and the last run's counts.

## Consequences

- The Review page drains without the owner: what nobody decides closes within the grace period, and the queue's
  verify budget is free for work agents can do. The owner can still decide anything first; the backlog keeps what
  they want to keep.
- No standard drops: a settled task writes no evidence, publishes nothing and changes no claim's status. A claim that
  needed a person's read stays single-source (or stale, or contested), as its evidence says.
- A settled `fill_gap` counts as failed on the Work page and in an old round's progress, and a settled
  `verify_claim` or `write_event` as cancelled. The task's notes say it was settled; the counts don't tell it apart.
- A settled task's work is lost only until something changes: the window returns after 30 days, the claim after 60
  or with a readable lead, the story with a new candidate. If the queue fills with tasks that settle again and
  again, lengthen `RETRY_DAYS` or the waves' `retry_after_days["failed"]`, or rate the publishers agents keep
  needing.
- Held drafts, pictures and rewrite edits still wait for the owner. If they pile up, a later decision could retract a
  never-published draft after a longer period, once a retraction can be undone from the console.

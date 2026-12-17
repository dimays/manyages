# 0056 — The gap engine restarted: parked tasks off the caps, short-lived branches measured, a foundations lane for older history

**Status:** proposed (December 2026); amends [0026](0026-content-waves.md) (what counts against the caps, which branches are measured, a second lane and its priority); amends [0027](0027-caps-after-round-3.md) (part of the daily cap goes to the older waves); refines [0046](0046-the-owners-review-queue.md) (a task that waits for a person holds its window, not its branch or its wave); refines [0051](0051-completeness-quizzes-and-grades.md) (rewrites use the same open count and the same measured windows)

## Context

On December 16, 2026 `/healthz` showed 240 queued `fill_gap` tasks, but four filler agents each claimed one task and
then got `{"task": null}`. The round published one new event. Three causes in the content waves (ADR 0026):

1. **Parked tasks held the caps.** A task released with `needs` (a page only a person may read: ADR 0046) stays
   `queued`, and the queue never offers it again until a person decides. But `gap_waves` and `completeness_rewrites`
   counted it as open: against `max_open_per_branch`, so one parked task blocked its branch from any other gap task,
   and in the active wave's outstanding count, so W1 never dropped below `advance_below` and never advanced. On the
   live content with every queued task parked (a simulation: 72 tasks), the next run queued nothing, W1 had 176
   outstanding, and no agent could claim anything.
2. **Short-lived branches were never measured.** A branch counts in a window only when it is alive for half of it.
   A branch shorter than half of every window it touches was a gap nowhere: on the live content, nine branches in
   the waves' years, among them the Akkadian Empire (0 events), the Qin and Sui dynasties, the Rashidun Caliphate, the
   North German Confederation (1 event each), Epicureanism and the First World War (2 each).
3. **Strict recency.** Older waves got nothing until the newer ones were done. 1945–2000 has 1,774 events; 3000–500
   BCE has 190.

## Decision

**Parked tasks are off the caps.** One predicate, `governance.waves.workable_q()` (queued or claimed, and no
`payload["needs"]`), with `parked_q()` beside it, is what both jobs count against `max_open_per_branch` and what the
active wave's outstanding count uses. A parked task's window stays suppressed (`suppressed()` says `parked`), so no
duplicate is queued while the owner decides; its payload and priority are still refreshed, and it is still cancelled
when its window fills. The run summary, `waves status` and the digest report parked tasks per wave.

**A short-lived branch is measured in one window.** A branch alive for `min_overlap` of no window of any wave, on its
own grid, is measured in the one window that holds most of its life (ties: the larger share of the window, then the
more recent wave, then the earlier window). It is no one's peer, so no other branch's median moves, and no other
window changes. Its whole life is in that window, so besides `empty` and the peers' `sparse` it is `sparse` with
fewer than `short_lived_min_events` (3) events: a beginning, a middle and an end. All nine branches above become gaps.
A branch whose life misses every wave (Natufian culture, the Peopling of the Americas, the Neolithic Fertile Crescent,
all ending before 3500 BCE) is still measured nowhere. `completeness_rewrites` uses the windows `detect()` measured,
so a short-lived branch's window can get a rewrite too.

**A foundations lane.** `foundations_share` (0.4, in `DEFAULTS`, overridable through `GAP_RULES`) of
`FILL_GAP_TASKS_PER_DAY` is reserved for gaps in the waves *older* than the active one. Each run fills this lane
first: one gap per older wave in turn (W2, W3, … W6, W2, …), each wave's gaps best first by `foundations_order()`: a
short-lived branch's window first, then prominence (the importance parts other than the event count: link degree,
pageviews, completeness need) less half the event count's rank, so important branches with few events come first.
What the lane does not use goes to the active wave and those after it, which are queued as before.

**How the lane's tasks get claimed.** Claims go by highest priority, then oldest. With one band per wave the older
lane would sit under every active-wave task and starve. So:

- a foundations task gets `FOUNDATIONS_PRIORITY` (69), and the waves' own priorities now stop at 68 (a band of ten
  per wave plus importance 0–8). The foundations tasks are always claimed first;
- to keep them from taking all the work when agents do less than the cap, the lane holds at most
  ⌈`foundations_share` × the `fill_gap` tasks finished a day over the last `foundations_days` (7)⌉ workable tasks open
  (at least 1, at most its daily quota). Each daily run tops the lane up to that number.

So of what agents actually finish in a day, about `foundations_share` comes from the older waves and the rest from the
active wave. All of it is computed from the queue's rows and the clock: the same state gives the same tasks and
priorities. The lane is recorded in the payload (`lane`), and a task's lane follows the active wave: when the active
wave advances onto a foundations task's wave, the next refresh gives it that wave's band and `lane: waves`, and it
counts toward that wave's outstanding.

## Consequences

- On the live content (simulated: every queued task parked, 13 tasks finished a day): the next run queues 30 tasks
  (25 in W1, one in each of W2–W6) where it queued none, and agents can claim 30 where they could claim none. W1's
  outstanding count is 104 (real work) where it was 176.
- Ancient and medieval history grows every day the agents run, about 40% of their `fill_gap` work, while the active
  wave goes on. W1 advances more slowly than it would with the whole cap.
- A parked task no longer holds its branch, so a branch can have `max_open_per_branch` workable tasks plus any number
  waiting for the owner. The Review page is where those wait (ADR 0046).
- Priority 69 is the foundations lane's alone. The kinds table and the content-waves guide chapter say so; a
  deployment that changes the bands must keep the lane above them.
- The throughput measure counts every finished `fill_gap`, rewrites included. With no finished task in the last week
  (a new deployment, a pause), the lane holds one task open.
- Short-lived branches add gaps (nine on the live content) and branch-windows to coverage.

## Alternatives considered

- **Foundations tasks in their own wave's band**: they would starve whenever the active wave has enough tasks, which
  is always.
- **Foundations tasks in the active wave's band, by importance**: the lane favors branches with few events, which have
  low importance, so most would still sit under the active wave's tasks.
- **Priority 69 with only the daily quota as a limit**: when agents finish fewer tasks a day than the quota (16 of 40),
  the lane would take all their work and the active wave would stop.
- **Interleaving priorities across both lanes each run**: exact, but it rewrites every queued task's priority every day
  and gives up the wave bands. The open limit gives the same share with one number.

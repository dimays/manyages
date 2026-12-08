# 0054 — Source standing: state and slanted outlets corroborate, but never stand alone

**Status:** proposed (December 2026); refines [0009](0009-fact-base.md), [0010](0010-publishing-rule.md) and [0018](0018-single-source-marker.md)

## Context

ManyAges aims to be as objective a record of history and current events as can be made, and must not repeat
state or corporate propaganda. Ratings batch 5 (ADR 0053) opened news outlets to our scrapers, among them state
media (VOA, RFE/RL, Ukrinform, Taiwan's CNA, Saudi- and Emirati-owned papers) and outlets with an editorial line.
Until now the fact base weighed a publisher only by its tier. Any non-Wikipedia publisher could then be the second
witness that corroborates a claim or satisfies the publishing rule, and two outlets of one government counted as
two independent witnesses.

The owner's rule (2026-12-08): single-source entries are allowed only for Wikipedia and other reputable, low-bias
reporting. Biased publications may not qualify an entry on their own.

## Decision

**Every publisher has an editorial standing** (`Publisher.standing`, with `state_of` and `standing_basis`):

| standing | criterion | its evidence |
|---|---|---|
| `independent` | Editorially independent, and established as reliable. That means privately owned, or a public broadcaster whose independence is protected by law, and either Wikipedia's Perennial sources list (WP:RSP) rates it generally reliable or a Reliable sources Noticeboard RfC reaches clear consensus that it is reliable. | May stand alone. |
| `state` + `state_of` | Owned or controlled by a government, ruling family or ruling party, or government-funded with a mandate to present its view. This holds whatever WP:RSP says: VOA is "generally reliable" there and is still `state`. | Corroborates only. All `state` outlets of one government are one witness (`state:US`). |
| `limited` | WP:RSP "no consensus", "marginally reliable" or "biased"; an advocacy outlet; an aggregator; or not assessed at all (the cautious default). | Corroborates only. |
| `unreliable` | WP:RSP "generally unreliable", "deprecated" or "blacklisted". | Ignored: not evidence. |
| `""` | Not rated. These are publishers from before this decision: scholarship, archives, official bodies. | As before: may stand alone. |

- **Only outside references, never our own judgment.** The rating uses WP:RSP, Reliable sources Noticeboard RfCs
  and the ownership or funding sentence in the outlet's Wikipedia article. Each is quoted in `standing_basis`. The
  same rule applies to every country, the US included. Rating sites such as Media Bias/Fact Check are not used.
- **`independent` needs high confidence.** A ratings record carries `standing_confidence`, and an `independent`
  rating at anything less is applied as `limited`. For example, SVT's reliability rests on an RfC that closed with
  no formal outcome, so SVT is `limited` until a person promotes it in the admin.
- **Where it bites:**
  - `confidence.assess_detail` drops `unreliable` rows, keys `state` witnesses by government, and counts only
    witnesses that may stand alone toward `corroborated`.
  - The publishing rule asks `lacks_qualified_source()`, which means no supporting witness besides Wikipedia
    may stand alone. The publishing rule's 14-day grace period for this year's events is unchanged.
  - The sweep's `no_second_source` tasks and the `second_source` job ask the same question.
  - The page's "Single source" marker counts only witnesses that may stand alone. It now reads "rests on one
    independent source".
- **What agents see:** standing appears in task sources, evidence payloads and `GET policy`. The skills tell
  writers to attribute what state outlets say ("according to Russia's state news agency TASS") and never to take
  their framing.
- **Batch 5 carries the first standings** (23 outlets, read 2026-12-08):
  - `independent`: PBS, Global News, Meduza, The Times of Israel.
  - `state`: VOA and RFE/RL (US), Ukrinform (UA), Focus Taiwan (TW), Arab News (SA), The National (AE),
    Yonhap (KR).
  - `limited`: SVT, InSight Crime, The Korea Herald, Middle East Eye, allAfrica, Premium Times, Notes from Poland,
    Euronews, Africanews, swissinfo.ch, The Tico Times.
  - `unreliable`: Wikinews.

  A news outlet opened by a later batch gets its standing in the same record.

## Consequences

- An entry can no longer be published, or marked corroborated, on Wikipedia plus a state or slanted outlet. Those
  entries wait for an independent source, and the second-source search looks for one.
- Two state outlets of one government no longer corroborate each other.
- Claims supported by any outlet still gain confidence from it: they are just never *qualified* by it.
- Most readable news outlets are `limited` or `state` today, so current events still lean on Wikipedia plus an
  independent or official source. The owner can promote an outlet in the admin with a reason, or a later batch can
  re-rate it when WP:RSP or an RfC changes.
- Publishers rated before this decision keep their old weight until someone rates them. Every news outlet opened so
  far has a standing.
- The page text changed, so publish with `--force` after deploying (the content may be unchanged).

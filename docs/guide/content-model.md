---
title: The content model
summary: The tables that hold what the timeline says (branches, events, their links, places and pictures), how dates and order are stored, and the service layer every write goes through.
order: 20
covers:
  - timeline/**
  - "!timeline/migrations/**"
  - site/SCHEMA.md
  - site/canonical.mjs
  - site/template.html
  - tests/test_apply_edits.py
---

The timeline is made of branches (a people, state, faith, idea or era, drawn as a
lane that starts, splits, merges and ends) and events (moments or spans on a
branch). This chapter covers the tables in `timeline/` that hold them, how their
dates and order are stored, and the small set of functions every write goes
through, including the command that applies a reviewer's edit file.

Every table here is **canonical**: it holds the content readers see, and it
accepts writes only inside `revisions.revising()`, each one recorded (see
[revisions](revisions.md)). The field-level detail is in each model's
`help_text` in `timeline/models.py`. [The data model](../data-model.md) has
every table and an entity diagram. The authoring rules for content (lengths,
citation rules, style) are in [site/SCHEMA.md](../../site/SCHEMA.md).

## The tables at a glance

| Model | Name in the legacy files (`archive/site-data/`) | What it holds |
|---|---|---|
| `Region` | `region` | A lane group on the page (cosmos, life, humans, global, faiths, culture, mideast, europe, africa, southasia, eastasia, americas, oceania), with a name and `position`. |
| `Entry` | `id` | Anything with an id: the shared part of a branch or an event. |
| `Branch` | `TL.add({branches})` | A lane: `name`, `region`, `start`/`end`, dates as written, origin note. |
| `Event` | `TL.add({events})` | A moment or span on a branch: `title`, `y`/`end`, `when`, `imp`. |
| `BranchLink` | `parents`, `into`, `TL.origin` links | A branch's link to another branch. |
| `EventLink` | `link` | An event's contact or conflict with another branch (a dashed connector). |
| `Connection` | `TL.enrich` connections | A sourced link from one entry to another. |
| `Location` | `TL.geo` | Where an entry happened, for the globe. |
| `PaleoPin` | `site/globe-assets.json` `pts` | Where a present-day point lay millions of years ago. |
| `Image` | `TL.image`, `images` | An openly licensed picture: a file in `site/images/` or the source's own copy by URL ([ADR 0048](../adr/0048-event-images.md)). |

Citations are not in this app. An entry's sources are `Claim` and `Evidence`
rows in `evidence/` that point at the `Entry` (see
[evidence and fact-checking](evidence-and-fact-checking.md)).

## Entries: one id namespace for branches and events

`Entry` holds what branches and events share. `Branch` and `Event` are Django
multi-table children of it: each branch or event is two rows, one in
`timeline_entry` and one in `timeline_branch` or `timeline_event`, with the same
primary key (the child's `entry_ptr_id`).

| Field | Meaning |
|---|---|
| `slug` | The stable id (the legacy `id`). Kebab-case (`SLUG_RE`: `^[a-z0-9][a-z0-9-]*$`), unique across both kinds. |
| `kind` | `branch` or `event`. Set by `Branch.save()` / `Event.save()`, never edited. |
| `status` | `draft` (the default), `review`, `published` or `retracted`. Only `published` reaches a snapshot (see [publishing](publishing.md)). |
| `text` | One or two sentences, every claim supported by the entry's citations. |
| `why` | "Why it matters" (`TL.enrich`). Blank means the entry has none. |
| `sort_key` | Its place in the snapshot's order (see [How entries are ordered](#how-entries-are-ordered)). |
| `created_at`, `updated_at` | Set by Django. `created_at` starts the current-events grace period in the publishing rule. |

Because the namespace is shared, anything that can point at "an entry"
(claims, locations, images, connections) has a foreign key to `Entry`, not to
`Branch` or `Event`. `Entry.concrete` returns the `Branch` or `Event` behind an
entry. The legacy import refuses a dump in which a slug changes kind
(`publish/legacy.py` `LegacyImportError`).

### Branch fields

| Field | Meaning |
|---|---|
| `name`, `region` | Its label and lane group. `region` is protected: a region with branches can't be deleted. |
| `start`, `end` | Calendar years as doubles (see [How dates are stored](#how-dates-are-stored)). `end` null means it continues to today. A check constraint requires `end > start`. |
| `start_when`, `end_when` | The dates as the source writes them ("509 BCE"). `end_when` keeps null and `""` apart, because the snapshot does (a null `end_when` writes no `endWhen` key; `""` writes `"endWhen": ""`). |
| `start_precision`, `start_approximate`, `start_date` and the `end_` trio | Derived from the text (see below). Read-only in the admin. |
| `origin_note` | `TL.origin`'s note. Null means the branch has no origin block; an empty `links` list is allowed. |

### Event fields

| Field | Meaning |
|---|---|
| `branch` | The branch it sits on (protected). |
| `title` | ≤ 60 characters by the style rules. |
| `y`, `end` | Calendar years as doubles; `end` for an event with duration (a war, a reign). A check constraint requires `end > y`. |
| `when` | The date as written ("15 March 44 BCE"). |
| `precision`, `approximate`, `date`, `end_date` | Derived from `when`. |
| `imp` | 1 = landmark (shown at wide zoom), 2 = notable, 3 = detail (constraint `event_imp_1_to_3`). |

Two trigram indexes (`branch_name_trgm`, `event_title_trgm`) serve duplicate
matching in ingestion; the `pg_trgm` extension comes from
`timeline/migrations/0001_initial.py`.

## Links between branches and to events

`BranchLink` is one branch's link to another, in two relations:

- `parent`: a branch it split from or grew out of (drawn as a split).
- `into`: what it became or merged into when it ended (drawn as a merge).

`position` keeps each list in its authored order. A branch may not link to
itself, and each (branch, target, relation) is unique.

**Origins.** `TL.origin` (where a branch came from) is stored across three
places: the note in `Branch.origin_note`, each origin link as a `parent`
`BranchLink` with `origin_position` set, a `how` and a `note`, and the origin's
citations on the branch's `origin` claim. The constraint
`branchlink_origin_is_parent_with_how` makes an origin link a parent link with a
`how`. The legacy build adds every origin link to `parents` too, so an origin
link is always also drawn. `how` is one of `HOWS` in `timeline/models.py`:

| `how` | Meaning |
|---|---|
| `independence` | won independence from |
| `split` | broke away from |
| `successor` | the state it replaced |
| `merger` | formed by uniting with |
| `conquest` | conquest |
| `peoples` | the peoples or cultures it came from |
| `context` | grew out of an era or crisis |
| `ideas` | intellectual or religious roots |
| `reaction` | arose in opposition to |

The page draws `peoples`, `context`, `ideas` and `reaction` lighter than
political lineage ([site/SCHEMA.md](../../site/SCHEMA.md), "Origins").

`EventLink` ties an event to another branch at that moment (the legacy `link`).
The page draws one, so the snapshot writes only the first by `position`; the
table allows several, unique per (event, branch).

`Connection` is `TL.enrich`'s link from one entry to another (event or branch),
with a note the build caps at 90 characters. `position` is unique per source.
Connections, like `why`, appear in the snapshot only when the entry has a
`why`.

## Places and pictures

`Location` (one per entry) is `TL.geo`, for the globe in the side panel:

| `scope` | Means | Required |
|---|---|---|
| `place` | a city, site or battlefield | `lat`, `lon`, `radius_km` (30–150 km by the schema), `label`, an https `src` |
| `region` | a country, empire, sea or basin | the same, with `radius_km` roughly covering it |
| `global` | worldwide | nothing else |
| `cosmic` | before Earth or beyond it | optional `scale`: `solar-system`, `galaxy` or `universe` |

Check constraints in `timeline/models.py` hold these: `location_place_complete`,
latitude and longitude ranges, `radius_km` in (0, 6000], and `scale` only for
`cosmic`. `src` is a page whose own coordinates are the place meant.
`radius_km` is the snapshot's `r`.

A `Location` is optional. `add_event` and `add_branch` in an edit file carry
one only when the op has a `geo`, and no edit-file op adds one to an entry that
already exists (`edit` changes text, dates, branch, links and importance). The
page still gives an entry without one a globe for its date, with no marker and
the caption "Location data not found", and the build counts those entries
(Publishing, "The panel's globe").

`PaleoPin` records where a present-day coordinate lay at one of the PaleoDEM
slices (`slice_ma`, millions of years ago), from the PALEOMAP plate model via
the GPlates Web Service. The import reads them from
`site/globe-assets.json`. They make the positions queryable; the page still
reads the JSON file, and pins are not part of the snapshot.

`Image` is `TL.image` and a snapshot's `images`. `src` is either a path under
`site/images/` (the legacy set, PD or CC0, kept next to the page) or, since
[ADR 0048](../adr/0048-event-images.md), the source's own resized copy by its https URL (a Wikimedia
thumbnail, the Library of Congress's derivative, the Smithsonian's delivery service, NASA's rendition),
never re-hosted or altered; the constraint `image_src_local_or_https` allows nothing else. `width` and
`height` (the snapshot's `w`/`h`) are the size shown. Then the caption (`title`), `alt` (what the picture
shows; empty: the title is read), `credit`, `license`, `license_url` (the snapshot's `licenseUrl`) and the
source `page`. `image_license_open` accepts a license starting "PD", "Public domain", "No known
restrictions" (the Library of Congress's rights advisory), "CC0", "CC BY <version>" or "CC BY-SA
<version>"; non-commercial, no-derivatives and closed licenses are refused. `image_attribution_complete`
refuses a CC BY or CC BY-SA picture without a credit and a license URL: the attribution travels with it.
`sensitive` marks a picture likely to disturb (war dead, atrocities, executions, disasters with victims,
graphic medicine). Images are ordered by `position`, unique per entry; the page shows the first.

New pictures are written by the `image_search` job or the owner's Review page (`ingest/images.py`,
[Ingestion](ingestion.md#pictures-for-events-image_search)), through `services.apply_changes` inside
`revising()` like any canonical row. The admin can edit one too (as `human:<username>`).

**On the page** (`site/template.html`, between `// <images>` and `// </images>`): `imageBlock` renders the
first picture in the event panel (a branch's when the marker is the branch's), with `loading="lazy"`,
`decoding="async"`, `referrerpolicy="no-referrer"`, its width and height (no layout shift; CSS caps it at
300 px high), a caption with the credit, the license (linked to `licenseUrl` when there is one) and the
source page. A `sensitive` picture renders blurred (`figure.pic.blurred`) behind the notice "This image may
be disturbing." and a native "Show image" button: while hidden, the picture has no alt text and its link is
out of the tab order; `revealImage` unblurs that one figure, restores both, and moves focus to it. The
choice isn't remembered: the panel drawn again blurs it again. `site/test-images.mjs` (run by
`tests/test_site_images.py`) checks both renderings and the reveal.

## How dates are stored

A date is stored twice: as a number the page can place, and as the text the
source supports.

- **The number** (`Branch.start`/`end`, `Event.y`/`end`) is a calendar year as
  a double: positive CE, negative BCE or years ago, fractions for modern
  dates. 13.8 billion years ago is `-13.8e9`; June 1945 is about `1945.48`.
  `timeline/dates.py` `decimal_year()` converts a day: year plus
  (day of year − 1) / days in the year, rounded **up** to three places (a day spans about 0.0027, so the
  rounded value stays on that day; nearest rounding put June 26, 1945 on the 25th), and `date_from_decimal()`
  is its inverse. `ingest.candidates` re-exports it; the page's own cursor readout is a separate, approximate conversion.
- **The text** (`start_when`, `end_when`, `when`) is written exactly as the
  source supports it: "c. 3100 BCE", "4.54 ± 0.05 billion years ago",
  "April 12, 1861".

The number and the text are the truth. The snapshot is built from them, never
from the derived fields.

### Derived fields

`timeline/dates.py` `parse_when()` reads the text and returns a `DateInfo`:
how fine the date is, whether it is hedged, and the exact calendar date when
the text names a CE day. It never guesses past the text. The first rule that
matches wins:

| Text contains | Precision | Exact date |
|---|---|---|
| "billion" or "Ga" | `billion_years` | none |
| "million" or "Ma" | `million_years` | none |
| "years ago" | `thousand_years` | none |
| a CE day, US style ("April 26–29, 1994") | `day` | start, and end for a range |
| a CE day, day-first ("20 July 1969") | `day` | start |
| a BCE day ("15 March 44 BCE") | `day` | none (Python dates are CE only) |
| a month and year | `month` | none |
| "millenni…" | `millennium` | none |
| "century" or "centuries" | `century` | none |
| a decade ("1960s") | `decade` | none |
| anything else | `year` | none |

`approximate` is true when the text hedges: "c.", "ca.", "circa", "about",
"around", "approximately", "possibly", "probably", "perhaps", "debated",
"traditionally", "by", "before", "after", "or", "from", "±", "?" or "/"
(`APPROX` in `timeline/dates.py`). A text counts as BCE when it contains
"bce", " bc" or "years ago".

`timeline/services.py` `branch_date_fields()` and `event_date_fields()` turn
those into model fields; a branch's `end_date` is the end of the `end_when`
range when it has one. The services and the import recompute them on every
save. **The admin does not**: editing `when` there leaves the derived fields
as they were, so prefer the services for date changes.

### How the page places a date

The page draws time on a logarithmic scale, so deep time is compressed and
recent centuries get most of the width. The scale is defined at the top of
the page's script in `site/template.html` ("time scale"):

```js
const NOW = /* the current date as a decimal year, computed in the browser */;
const C = 40;
const sOf = (y) => -Math.log10(Math.max(NOW - y, 0) + C);   // year → position
const yOf = (s) => NOW - (Math.pow(10, -s) - C);             // position → year
```

The position `s` is minus the log of "years before now, plus 40". One unit of
`s` is a factor of ten in years before now; the constant `C` (40 years) keeps
the last few decades from stretching without bound, and a date in the future
sits at now. With `NOW` late in 2026:

| Year | `s` |
|---|---|
| now | −1.60 |
| 2000 | −1.83 |
| 1900 | −2.22 |
| 1000 | −3.03 |
| 3000 BCE | −3.70 |
| 300,000 years ago | −5.48 |
| 66 million years ago | −7.82 |
| 13.8 billion years ago | −10.14 |

Since `NOW` comes from the reader's clock, the same content shifts slightly
year to year; nothing stored depends on it. The branch rules measure branches
on the same scale: `governance/metrics.py` copies the constant as `C_YEARS`
(see [branch governance](branch-governance.md)).

The view can be panned a little past both ends of time (`clampView()`): past
now by 8% of the visible span or 72 px, whichever is more (at most 20%), and
before the Big Bang by 4% or 24 px, so the latest dots and their labels clear
the right edge on a phone as on a wide screen. An event's label is written
rightward from its dot; one that would run past the right edge ends at its dot
instead, and every label is kept 8 px (`LABEL_EDGE`) inside the canvas, so a
dot just past the left edge keeps its label in view.

The vertical lines on the canvas are the date grid, the "now" line, the
selection's cursor or period, and the dashed contact/blending links (an
event's `link`), which run straight down through every lane between the two
branches. Those links are drawn faint (alpha 0.28, 0.6 for the selected
branch's, strong only when hovered or selected). Every label drawn on the
canvas (event titles, branch names, the "from …" origin, region headers) goes
through `haloText()`, which strokes a halo in the page background (`--bg`)
under the text, so lines stop at the letters in both themes; rail names keep
their small background chip.

## How entries are ordered

The page breaks ties in its sorts by array order, so the snapshot lists
entries in a fixed order, and that order is data
([ADR 0007](../adr/0007-one-snapshot-shape-byte-identical-both-ways.md)).
`Entry.sort_key` holds it, as a **fractional index**: a key chosen to fall
between its neighbors, so inserting, deleting or moving one entry changes no
other key ([ADR 0008](../adr/0008-entry-order.md)), until a gap is used up:
then the entries around it get fresh, short keys in the same order
([ADR 0045](../adr/0045-short-sort-keys-and-json-errors.md)).

How the keys work (`timeline/ordering.py`):

- A key is a string of base-62 digits (`DIGITS`: 0–9, A–Z, a–z, in ASCII
  order) read as a fraction 0.k₁k₂k₃…. A valid key is non-empty and never ends
  in "0".
- Keys compare byte by byte. The column uses the "C" collation, so Postgres
  sorts exactly as Python does.
- `between(lo, hi)` returns the key with the fewest digits strictly between
  two others (the middle one of those; `None` is an open end). With an open
  end it takes a small step from the closed one, `1/APPEND_STEP` (1/62²) of
  the room left, so 5,000 appends after a list of 5,400 stay at six digits.
  The old rule halved the way to the end, a digit every six appends: a few
  hundred new events since the import pushed the last keys past the
  column's 64 characters, and `complete` failed with `DataError: value too
  long` (November 27, 2026). Inserting again and again at one point still
  halves that gap, a digit every six inserts.
- `respace(keys, i)` handles that: when `between` would return a key longer
  than `MAX_LEN` (16), it gives a window around index `i` (four entries each
  side, doubling until the fresh keys are at most `RESPACED_LEN`, 8, long;
  the whole list at worst) fresh keys from `spread`, with a place for the new
  one. Relative order never changes.
- `spread(n, lo, hi)` returns `n` evenly spaced keys at one width, the
  narrowest with room for about 60 inserts between neighbors. A fresh list
  of 5,400 gets keys of at most four digits (tested in
  `tests/test_ordering.py`).
- `reconcile(order, current, others)` makes keys follow a wanted order with as
  few writes as possible: the longest run of entries already in order (a
  longest increasing subsequence) keeps its keys; only the rest get new keys
  in the gaps, avoiding keys held by entries outside `order`.

Keys are unique per kind by a deferred constraint (`entry_sort_key_unique`),
so a reorder may pass through a moment of two equal keys inside one
transaction. Keys mean nothing beyond order: compare them only to each other,
and never type one by hand.

Because the constraint is deferred, two transactions that each append an entry
would read the same last key, write the same new key, and the second would
fail only at COMMIT (an `IntegrityError` there: the agent API's 500 when two
agents completed tasks at once, November 27, 2026). So every writer that picks
a key first takes the kind's order lock (`services._order_lock`: a
transaction-scoped `pg_advisory_xact_lock(ORDER_LOCK, hashtext(kind))`, in
`_last_key` and `place`): a second writer waits for the first to commit and
then reads its key. Tested with two threads in `tests/test_rounds.py`
(`ConcurrentAppendTests`).

Every new key comes from `services._new_key(kind, lo, hi)`, under that lock.
It returns `between(lo, hi)` when that is at most `MAX_LEN` long; otherwise it
reads the kind's keys, asks `respace`, and writes each neighbor's new key
through `apply_changes`, so each moved entry leaves a Revision (`sort_key`,
`updated_at`) and the snapshot's order is unchanged. The first append after
this change on a database with the old long keys respaces the crowded end
once (a few hundred Revisions). `tests/test_ordering.py` (`ShortKeyTests`,
`DenseInsertTests`) inserts 250 entries after one target and 210 appends
after a crowded end. The column is 255 characters wide (migration
`timeline/migrations/0005_sort_key_255.py`), a backstop: keys stay at 16 or fewer.

`apply_changes` also checks every text against its column before it saves: a
value longer than a `CharField`'s `max_length` is a `ValidationError` whose
key names the field (`{"location.label": ["301 characters, at most 300"]}`),
where Postgres's `DataError` would name none.

Where keys come from:

| Writer | What it does |
|---|---|
| `services.save_branch` / `save_event` | A new entry goes after the last of its kind (`_new_key(kind, last, None)`). |
| `services.place(entry, after=slug)` or `before=slug` | Moves one entry; writes its key only, unless its gap is used up (then its neighbors are respaced too). |
| The loader (`publish/legacy.py` `_sort_keys`, `import_legacy`) | `reconcile()` against the file's order: removing an entry writes nothing, inserting or moving one writes one key. |
| Migration `timeline/migrations/0003_entry_sort_key.py` | Gave existing rows evenly spaced keys in their old (position, slug) order, as `job:migrate`. |

Since the cutover ([ADR 0021](../adr/0021-the-cutover.md)) nothing imports
over Postgres, so an entry you `place()` stays where you put it. (Loading a
file with `import_legacy` reorders the entries it has to that file's order.)

## The service layer: how to write content

Every write to a timeline table goes through `timeline/services.py`, inside
`revising()`. The database refuses anything outside `revising()`; the services
add two things the database can't: derived fields kept in step, and only real
changes written, so re-applying the same content leaves no Revision.

```python
from revisions import revising
from timeline import services

with revising("agent:claude-writer", reason="write_event from candidate 412", task=task):
    event, result = services.save_event(
        "ww2-dday", branch="world-war-ii", y=1944.43, when="June 6, 1944",
        title="D-Day landings in Normandy", text="…", imp=1, status="review",
    )
    services.place(event, after="ww2-normandy-planning")
```

| Function | What it does | Returns |
|---|---|---|
| `apply_changes(obj, values)` | Sets `values` on `obj` and saves only the fields that differ (plus `updated_at`, when the model has it). A new object is saved whole. | `"created"`, `"updated"` or `"unchanged"` |
| `save_branch(slug, region=…, **fields)` | Creates or updates a branch by slug. `region` may be a slug or a `Region`. Recomputes the date-derived fields from `start_when`/`end_when` (the new ones or those stored). | `(branch, result)` |
| `save_event(slug, branch=…, **fields)` | The same for an event; `branch` may be a slug or a `Branch`. Derived fields follow `when`. | `(event, result)` |
| `place(entry, after=… \| before=…)` | Moves an entry within its kind to just after or before another (by slug). | the `apply_changes` result |
| `set_status(slug, status)` | Sets an entry's status. Doesn't check the publishing rule: agents publish through `evidence/publishing.py` instead (see [publishing](publishing.md)). | the `apply_changes` result |
| `delete(obj)` | Deletes a row. | nothing |

Every function calls `revisions.require_revising()` first, so it fails early
with a clear `RuntimeError` outside a `revising()` block.

Why compare before saving: Django's `save()` writes every column, and
`updated_at` changes on every save, so a plain `save()` of an unchanged
`Entry` still leaves a Revision. `apply_changes` writes nothing when nothing
differs.

New entries start as `draft`. There is no service for links, locations,
images or connections yet: the import writes those with `apply_changes` and
bulk creates, `governance/operations.py` with `apply_changes` and `delete`,
and an edit file's `links` and its added branches, events and connections
(below) the same way.

## Applying a reviewer's edits

A review of drafts or published entries ends in verdicts: approve, edit,
rename, reject, add a source, settle a conflict, add a missing branch, event
or connection. `manage.py apply_edits` (`timeline/edits.py`) applies a file of
them in one audited transaction ([ADR 0023](../adr/0023-edit-files.md), the
add ops [ADR 0025](../adr/0025-edit-files-add-entries-and-junk-actors.md)):

```bash
uv run python manage.py apply_edits var/reviews/2026-11-26-round1.edits.json --validate-only
uv run python manage.py apply_edits var/reviews/2026-11-26-round1.edits.json --actor human:owner --dry-run
uv run python manage.py apply_edits var/reviews/2026-11-26-round1.edits.json --actor human:owner
```

The file is a JSON list of operations. Each has `op`, `entry` (a slug; for
`add_branch` and `add_event`, the new entry's `id`) and a `reason`, and may
have a `note` that only the file keeps:

| `op` | Keys | What it does |
|---|---|---|
| `edit` | `fields`, `add_cites`, `remove_cites` | `fields` may set an event's `title`, `text`, `y`, `end`, `when`, `branch`, `links` (branch slugs, in order: they replace the event's links) and `imp`; a branch's `text` only (its structure changes through [proposals](branch-governance.md)). `save_event` / `save_branch` write them, the record claim's value is rewritten to match, and the entry's atomic claims are re-split and recomputed at once. `add_cites` items are `{"t", "u", "k"?, "stance"?, "method"?, "excerpt"?}` (stance `supports` or `partial`; method `agent_read` by default, `browser_read` or `human`): a new row on the record claim, or the existing row for the same page updated in place. `remove_cites` items are a URL, or `{"domain": …}` for every cite from one site. |
| `rename` | `to` | Changes the entry's slug on the same row, so its history, links, connections, claims, location, images and tasks follow (they all point at its primary key). Refused if `to` is taken, or while an open branch proposal names the old id. |
| `approve` | `override`? | An entry in `review` becomes `published` through `evidence.publishing.publish_entry`: the publishing rule applies, and an `override` note is recorded in the Revision ([publishing](publishing.md)). |
| `reject` | | A `draft` or `review` entry becomes `retracted`. |
| `add_evidence` | `url`, `stance`, `claim`?, `title`?, `excerpt`?, `method`?, `found`? | `record_evidence` on one of the entry's claims ([evidence](evidence-and-fact-checking.md#recording-evidence)). `claim` is a field name or `{"field", "key"}`, the record claim (`as_written`) by default, where only an existing cite's row can change (a new source there is an edit's `add_cites`). Without an `excerpt`, an existing row keeps its own. |
| `resolve_conflict` | `claim`?, `urls`? | Every `conflicts` row on the entry's claims (or one claim's, or only those URLs') becomes `unrelated` with `found_value.resolved` (who, when, the reason, what it was); the claims are recomputed. Nothing to resolve is a note, not a problem ([conflicts](evidence-and-fact-checking.md#conflicts)). |
| `add_branch` | `branch`, `origin`?, `geo`?, `status`?, `override`? | A new branch. `branch` has SCHEMA's Branch keys: `id`, `name`, `region` (one that exists), `start`, `end`? (null or absent: continues), `startWhen`, `endWhen` (required with an `end`), `parents`?, `into`?, `text` (≤ 240) and `cites` (at least one, the shape of `add_cites`). `origin` is TL.origin's `{note (≤ 300), links: [{id, how, note (≤ 100)}], cites}`, `how` from `BranchLink.How`; `geo` is TL.geo's `{scope, lat, lon, r, label, src}` (or `{scope: global}`, `{scope: cosmic, scale}`). `save_branch` writes the row; parents, into and origin links become `BranchLink`s as the loader makes them (an origin link marks its parent link, or adds one after the parents); the `as_written` and `origin` record claims get the cites; the atomic claims are split. |
| `add_event` | `event`, `geo`?, `status`?, `override`? | A new event: SCHEMA's Event keys `id`, `branch`, `y`, `end`?, `when`, `title` (≤ 60), `text` (≤ 240), `imp`, `link`? or `links`? (branch slugs, not its own), `cites`. `save_event` writes it, then its `EventLink`s, location, record claim and atomic claims. |
| `add_connection` | `to`, `note`, `why`?, `cites`? | A connection (TL.enrich) from `entry` to `to` (either may be a branch or an event), its note ≤ 90 characters, appended after the entry's others (the same target again changes that row's note). The snapshot writes connections only beside "why it matters", and the why claim's cites support every note, so an entry without a `why` needs `why` (≤ 700) and `cites` in the op; with one, `why` must be left out (or be the same) and `cites` are optional, but the why claim must end with a supporting cite. The why claim's value lists the connections in order. |

`add_branch` and `add_event` create the entry in `review`; `status:
"published"` then moves it through `publish_entry` as `approve` does (the
publishing rule, an `override` note recorded). An id that is already an
entry's is a problem, so running an add file twice changes nothing and says
which ids exist. Any op may name an entry, branch or link target that an
earlier op in the same file adds (an event on a new branch, a connection to a
new event); one added later is a problem, since the ops run in order.

URLs are matched up to percent-encoding, the host's case, `www.` and a
trailing slash (`norm_url`), so a file can name a page the way the review
does.

**Checked first, then all or nothing.** `check(ops)` reads no row but the
branches and regions named, and finds: unknown ops and keys, a missing reason,
a bad slug, a title over 60 or a text over 240 characters (`site/SCHEMA.md`),
`end` not after `y` (or `start`), `imp` outside 1–3, a link to the event's own
branch, a non-https or openstax.org URL, an excerpt over 25 words, the same
page added twice or added and removed, two renames to one id, an id used after
it was renamed or rejected, an added entry with no cites, an origin or
connection note over its limit, an unknown `how`, a location outside the
`Location` constraints, an id added twice, a reference to an entry added only
later in the file, and branches or regions that don't exist. If it finds anything, nothing runs.
Otherwise `apply()` opens one transaction and one `revising(actor)` block and
runs the ops in order, each in a nested `revising()` whose reason is
`apply_edits <file> #<n> <op> <entry>: <reason>` (over the agent API the file's
name is `round-<id>:<name>`, so each Revision names its round). The outcome records the
transaction's id (`Outcome.txid`, which every Revision of the file carries as
`Revision.txid`). An op that fails (an entry
that doesn't exist, a claim key it doesn't have, the publishing rule) rolls
back to its savepoint and is listed, and the rest still run, so the error
lists every problem; then the whole transaction is rolled back. A file is
safe to run again: unchanged edits write nothing, and approving a published
entry, rejecting a retracted one or renaming to an id that has already taken
the old one's place are notes.

**The diff.** After each op the command prints its notes and the Revisions
it wrote: `~ table row column: before → after` for an update, `+` an insert,
`-` a delete. `--dry-run` prints the same and rolls back. `--validate-only`
runs only `check()` and needs no `--actor`, so a file about drafts that a
database lacks can still be checked there. `--actor` is required otherwise
(`human:owner`, `agent:reviewer` …). The agent API's `edits/check` and
`edits/apply` ([work queue and agents](work-queue-and-agents.md#a-rounds-operations))
call the same `check()` and `apply()`, the first with `dry_run=True`.

Tests: `tests/test_apply_edits.py` (each op, both kinds of atomic failure, a
rename that keeps its references, the dry run, validate-only; the add ops: what
each writes and how it reaches the snapshot, an event on a branch added
earlier in the file, the publishing rule on a new event, a connection needing a
why, their limits and order, and their dry run).

## The snapshot shape

The snapshot (what the page is built from) has one shape, declared in
`site/canonical.mjs` `KEYS` and mirrored in `publish/content.py` `KEYS`: the
keys of each object in a fixed order, and only the keys
[site/SCHEMA.md](../../site/SCHEMA.md) defines. Null is kept only for a
branch's `end` (it continues); elsewhere null and absent mean the same to the
page and null is dropped (`NULL_MEANS_SOMETHING`). Unknown keys are dropped and
counted, and the build warns about them. How each row becomes a snapshot key
is in [publishing](publishing.md#from-rows-to-the-snapshot).

An event's keys, in order, are `id`, `branch`, `y`, `end`, `when`, `title`,
`text`, `imp`, `link`, `cites`, `geo`, `images`, `why`, `connections`,
`whyCites` and `singleSource`. The last is the one key no table stores:
`manage.py publish` sets `"singleSource": true`
on an event whose supporting evidence, on its record claim and that claim's
atomic parts, comes from at most one independent witness that may stand
alone (all of Wikipedia counts as one; `state` and `limited` outlets don't
count, ADR 0054), and leaves it out otherwise. It is a **derived** key
(`publish/content.py` `ADDITIVE`): never stored, and ignored when a snapshot
is loaded ([ADR 0018](../adr/0018-single-source-marker.md)).
In `site/template.html`, `renderPanel()` shows it as a quiet "Single source"
note ("Everything here rests on one independent source so far."; the `.single` style) under the event's Sources heading, above the
list; nothing else on the page reads it, and there is no filter for it.

## Changing it

- **A new field on an entry that the page shows.** Change
  [site/SCHEMA.md](../../site/SCHEMA.md), `site/canonical.mjs` `KEYS`,
  `publish/content.py` `KEYS` (a test checks the two match), the model (a
  migration), `publish/legacy.py` (the loader) and `publish/export.py`
  (export), then run `make test` and `make roundtrip` (see
  [publishing](publishing.md#changing-it)).
- **A field only Postgres needs** (not in the snapshot). A model field and a
  migration; the round trip is unaffected.
- **A key the page shows that is derived at publish time**, like
  `singleSource`. No model field: compute it in `publish/export.py`, add it
  to both `KEYS` lists and to `ADDITIVE`, and describe it in
  [site/SCHEMA.md](../../site/SCHEMA.md) (see
  [publishing](publishing.md#changing-it)).
- **A new canonical table.** Its migration must call
  `revisions.sql.audit_table()`; `tests/test_revisions.py` fails until it does
  (see [revisions](revisions.md#changing-it)).
- **A new region.** Add it to `REGIONS` in `site/template.html` (name and hue)
  and to `REGIONS` in `infra/pages.py` (its name, for the entry pages),
  in `site/build.mjs` (validation) and in `publish/legacy.py` (names and
  order for the loader), and to the region list in
  [site/SCHEMA.md](../../site/SCHEMA.md).
- **A new date pattern.** Change `timeline/dates.py` and add a case to
  `tests/test_evidence_and_dates.py`. Existing rows keep the old derived values
  until they are saved again through the services or the import.
- **A change to the time scale.** `C` in `site/template.html` and `C_YEARS` in
  `governance/metrics.py` must stay equal, and the branch rules' thresholds
  are measured in `s`: changing the scale means bumping `METRICS_VERSION` and
  `RULES_VERSION` in `governance/thresholds.py` (see
  [branch governance](branch-governance.md)).
- **Reordering entries.** Use `services.place`; never write `sort_key` by hand.
  A change to the key format needs an ADR amending
  [ADR 0008](../adr/0008-entry-order.md) and a data migration.

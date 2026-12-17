# 0059 — The page's welcome picks its ways in from the content, Back walks the entries a reader opened, and an entry links to its permanent page only where the server has one

**Status:** proposed (December 2026)

## Context

The page opened on a guide: two dense paragraphs and a keyboard table, which on a phone covered nearly half the
screen and offered no place to start. Selecting an entry replaced the address (`history.replaceState`), so Back left
the site instead of returning to the entry before. There was no visible way to copy or share an entry's link. The
owner wants a page that stays fresh without anyone curating it.

The server is gaining pages of its own for each event (`/e/<id>`) and branch (`/b/<id>`). The same `timeline.html`
also runs from a file and on static servers that have no such pages.

## Decision

**The welcome** is short: one line on what the page holds, a "Surprise me" button (key `R`), "On this day" and
"Start here". The keyboard and mouse help and the note on sources fold away under it. On a portrait phone the welcome
is a 34vh sheet, so the timeline stays the larger part of the screen.

- **On this day** lists the events whose date text names today's month and day, landmarks first (`imp` 1, then 2,
  then 3), then oldest first, four shown and the rest behind a disclosure. A day counts when the text names it:
  "March 15, 44 BCE", "15 March", either end of "December 16–19" or "March 26 – December 16". Asides in parentheses
  or brackets ("(IMF approval December 16)", "[O.S. October 25]") are not the entry's date, and a day qualified as
  approximate ("c. March 15", "before May 3") is not marked. On February 28 of a common year, February 29's events
  come along. On a day with none, the section is not shown.
- **Start here** is one event per stretch of time (deep time, prehistory, ancient, medieval, early modern, modern,
  since 1945): the landmark most woven into the rest (its connections both ways, a picture, a "why it matters"),
  then the most cited, then by id. It is chosen from whatever the release holds, so it names no ids and loses nothing
  when an entry goes.
- **Surprise me** opens a landmark or notable event at random, not one of the last 20 it showed.

**History.** An entry opened on purpose (a click, a search, a link, the welcome) is a new history entry. Stepping
(arrow keys, Earlier / Later) is one entry per burst: the first step after 800 ms without one pushes an entry, and the
steps after it only update it, so a held key adds one entry and Back returns to where the burst began. Closing the
panel is an entry too, so Back reopens what was closed. Back and Forward themselves write nothing. `#<id>` links work
as before.

**Links.** Each entry has "Copy link" ("Share link", with the system share sheet, on a touch screen that has one).
Served over http(s) the link is the page's own address with `#<id>`; from a file it is the canonical site's.
"Permanent page" links to `/e/<id>` or `/b/<branch>`, and shows only when the page is served over http(s) **and** the
server answers a HEAD request for that kind of page with an HTML 200. The page asks once per kind per visit, the
first time a panel needs it, and keeps the answer; a 503, or a 404 that names a release (an entry one process doesn't
have yet, just after a publish), is no answer, and the next entry asks again.

**Accessibility.** Controls are at least 40 px each way on coarse pointers. What the canvas selects is announced once,
after the keys pause, in one polite live region; the panel is no longer a live region, so nothing is read twice. The
search is a combobox over a grouped listbox. The era button whose view is on screen is pressed (`aria-pressed`), the
theme button says what it does, panel chips are buttons, every control shows a focus ring, and reduced motion stops
the glides, the ripple and the flash. The light theme's faint text darkens to pass 4.5:1 on white.

## Consequences

- The page is different every day with no one choosing. On the December 16 release every day of the year has at least
  one event (a median of 9, at most 41); a day with none would simply have no list. "On this day" depends on the date text's style ("Month D, YYYY"); the parser also reads
  "D Month" and ignores asides, and the tests in `site/test-reader.mjs` hold its rules.
- "Start here" changes only when the content does. It favors densely connected landmarks, so it leans to wars,
  revolutions and empires; a different score would be a small change in one function.
- One HEAD request per visit for the permanent-page check (two if the reader opens both an event and a branch). The
  alternative, a flag the server writes into the page, would make the page differ by host and couple it to the
  server's routes; the request is cheaper than that coupling.
- History is now longer: a reader who opens twenty entries has twenty Back steps. A held key or fast stepping does
  not add to it.
- What would make us revisit it: readers sharing `/e/` links more than `#` links (then "Copy link" should copy the
  permanent page), or a server that answers HEAD differently from GET.

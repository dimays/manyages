# 0058 — The page is sent gzip, and every entry gets a page of its own, from the live release

**Status:** proposed (December 2026); amends [0024](0024-the-app-serves-the-page.md) (what the web process serves, and how)

## Context

`/` is the live release's `timeline.html`, 5,568,910 bytes on December 16, 2026, and the web process sent it
uncompressed whatever the client accepted; gzip -9 makes it 1,514,057 bytes. `outlines.js` (1.6 MB of text) was the
same. Nothing else answered: `/robots.txt`, `/sitemap.xml` and `/feed.xml` were 404s.

The timeline is one canvas page. Its 391 branches and 5,920 cited events have no address a search engine can index,
and a shared `/#<slug>` link previews as the whole site, not the entry. The content to say more is already in every
release (`content.json`); what a release added is in its `changes.json`, and when it was made in its
`manifest.json` (publish/release.py, publish/changes.py).

Constraints: the database is never in a reader's path (ADR 0001); one Heroku Basic dyno (512 MB) runs gunicorn with
up to two sync workers, each holding its own copy of whatever is cached; the store can have a bad minute; the data
host (`data.manyages.com`) answers the public routes too, and its admin, console and API carry CSRF tokens and
secrets.

## Decision

**Compression in the view, once per release.** `infra/site.py` keeps, per release and process, the page's bytes and
(made on the first request that accepts it) their gzip, level 9, `mtime=0`; the same for `outlines.js` (per
process: it changes only with a deploy) and for every page below. `accepts_gzip()` reads `Accept-Encoding` with its
q-values (`gzip;q=0` refuses, `*` allows). Each encoding has its own ETag (`"<version>"`, `"<version>-gzip"`) and
either one in `If-None-Match` is a 304; every compressible response says `Vary: Accept-Encoding` and its
`Content-Length`; HEAD sends the headers without the body. No middleware: only these public, secret-free views
compress, never the admin, the console or the API (BREACH). Standard library only.

**A page per entry.** `/e/<slug>` (an event) and `/b/<slug>` (a branch), rendered by `infra/pages.py` and
`infra/templates/infra/` from the live release's snapshot, read on first need and kept as an `Index` (entries by id,
each branch's events in the page's order). An event page has its date, title, text, where, why it matters,
connections, every source (title, publisher's domain, kind) with the single-source note (ADR 0018), the branch, the
events before and after it, the branch's events in order, and "See it in the timeline" (`/#<slug>`); a branch page
has its span, region, origins, what it grew out of and became, its events and its sources. A picture is shown with
its credit, license and source link; one flagged `sensitive` is not shown at all (these pages have no script to blur
it behind a choice, ADR 0048), only a note and a link to its source page, and it is never the preview image. Each
page has a canonical URL on `PUBLIC_SITE_URL`, a description, Open Graph and Twitter tags, and JSON-LD of type
`Article` (headline, description, URL, citations, image; no dates, which the content can't give in ISO form).
Everything is escaped by Django's templates; the JSON-LD escapes `<`, `>` and `&`. No JavaScript; light and dark by
`prefers-color-scheme`, the timeline's colors. A slug the release lacks is a 404 page that links home; a slug of the
other kind, or in capitals, redirects to its page. Rendered pages are kept, up to 400 per process.

**Crawlers.** `/robots.txt` on the public host allows the pages, disallows `/admin/`, `/ops/` and `/api/`, and names
the sitemap; on a host in `OPS_HOSTS` it disallows everything, and every public route there answers with
`X-Robots-Tag: noindex`; canonical URLs always name the public host. `/sitemap.xml` lists `/`, `/about` and every
entry page; only `/` has a `lastmod` (the live release's `created_at`), since nothing stored says when an entry last
changed. `/feed.xml` (Atom) lists the last 50 events added: `infra/feeds.py` walks the releases from the live one
back through each manifest's `previous`, reading `changes.json`'s added events, at most 40 releases, stopping at the
first release (whose "added" is the whole starting content), skipping entries the live release no longer has. An
entry's date is its release's `created_at`, and the feed says so. A release's part of that walk is kept in memory
(it never changes), so a new publish reads two small files. `publish` writes nothing new, and old releases work as
they are.

**/about** says how entries are made: jobs collect, AI agents draft from pages they read, separate agents review,
the publishing rule, the single-source note, re-checks and corrections, pictures and limits. Each statement is one
the code and the ADRs hold.

**Memory and failure.** Per process and release: the page and its gzip (about 7 MB), the index (about 15 MB with the
live content; 35 MB at the peak while `content.json` is parsed), the sitemap (0.5 MB) and up to 400 rendered pages
(under 10 MB). When `latest` moves, the old release's pieces go; its index is kept only until the new one is read.
A store that can't be read keeps everything in memory serving; a new release whose `content.json` can't be read
serves the previous index and asks again after `POINTER_TTL`, not on every request.

## Consequences

- The page reaches a reader in about a quarter of the bytes. The first gzip request after a publish costs each
  worker about a quarter of a second; the first entry page about half a second (the snapshot parsed).
- Each event and branch can be found by a search engine and shared with a preview that names it. Two hosts answer
  the same routes, but only the public one is indexed.
- Two workers hold two copies: about 110 MB each with everything warm, well inside the dyno's 512 MB. A much larger
  snapshot would call for a slimmer index (fewer fields) before a second dyno.
- The pages' look and words live in `infra/templates/infra/`, apart from `site/template.html`: a change to the
  timeline's colors or its region and origin labels (`infra/pages.py` `REGIONS`, `HOW_LABEL`) is made in both by hand.
  These pages are not page inputs (ADR 0029): a change to them needs a deploy, not a publish.
- The feed's dates are publish times. If the owner wants "what happened recently" instead, that is a different list
  (by `y`), not this one.
- A CDN in front later caches both encodings correctly by `Vary`.

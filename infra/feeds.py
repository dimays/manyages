"""/robots.txt, /sitemap.xml and /feed.xml, from the releases store only (docs/adr/0058-entry-pages-and-compression.md).

"Recently added" comes from what releases already store: each release's `changes.json` lists the entries it added
against the release readers had before it (`from`), and its `manifest.json` has the time it was made. `history()`
walks that chain back from the live release, newest first (and within one release, the latest-dated event first), until it holds FEED_SIZE added events or has read
FEED_RELEASES releases, and stops at the first release (its "added" is the whole starting content, not news). A
release is immutable, so what is read of one is kept (a few hundred bytes a release) and a new publish reads only its
own two files. An entry the live release no longer has is left out; one added twice (retracted, then added again) is
listed once, at its newest addition. Each entry's `updated` is the release's own time: when it reached readers, not
when it happened.

The sitemap lists the home page (with the live release's time as lastmod), the about page and every entry page,
without a lastmod for those: no stored date says when an entry last changed, and an invented one is worse than none.
"""

import json
import threading
from xml.sax.saxutils import escape, quoteattr

from django.conf import settings

from . import storage
from .pages import Index, absolute, describe, path_of

FEED_SIZE = 50  # entries in /feed.xml
FEED_RELEASES = 40  # releases read back at most, so a run of page-only releases can't make the walk long
_HISTORY_KEEP = 200  # releases remembered across publishes

_lock = threading.Lock()
_releases: dict[str, dict] = {}  # version → {"created_at", "previous", "first", "added": [(id, kind)]}


def reset():
    with _lock:
        _releases.clear()


def _read_json(version: str, name: str) -> dict | None:
    """A release's JSON file, or None when it isn't there (or isn't JSON). A store that can't be read raises, so a
    feed cut short by a bad minute is never kept for the rest of the release."""
    try:
        return json.loads(storage.read(storage.RELEASES, storage.release_key(version, name)))
    except (FileNotFoundError, ValueError):
        return None


def release_info(version: str) -> dict | None:
    """What the feed needs from one release, read once: its time, the release before it, and what it added. None
    when its manifest can't be read (an old or partial release ends the walk)."""
    with _lock:
        if version in _releases:
            return _releases[version]
    manifest = _read_json(version, "manifest.json")
    if manifest is None:
        return None
    previous = manifest.get("previous")
    info = {"created_at": manifest.get("created_at") or "", "previous": previous, "first": not previous, "added": []}
    if previous:  # the first release adds everything: it is not read, and the walk ends there
        report = _read_json(version, "changes.json")
        if report is None:
            return None
        info["added"] = [(row["id"], row["kind"]) for group in (report.get("by_branch") or {}).values() for row in group.get("added", ())]
    with _lock:
        if len(_releases) >= _HISTORY_KEEP:
            _releases.pop(next(iter(_releases)))
        _releases[version] = info
    return info


def history(ix: Index) -> list[dict]:
    """The events most recently added, newest release first: [{"id", "updated", "version"}]."""
    out, seen, version = [], set(), ix.version
    for _ in range(FEED_RELEASES):
        info = release_info(version) if version else None
        if not info or info["first"]:
            break
        added = [slug for slug, kind in info["added"] if kind == "event" and slug in ix.events]
        for slug in sorted(added, key=lambda i: (-ix.events[i]["y"], i)):  # within a release: the latest-dated first
            if slug not in seen:
                seen.add(slug)
                out.append({"id": slug, "updated": info["created_at"], "version": version})
        if len(out) >= FEED_SIZE:
            break
        version = info["previous"]
    return out[:FEED_SIZE]


def created_at(version: str) -> str:
    info = release_info(version)
    return info["created_at"] if info else ""


def robots(ops_host: bool) -> bytes:
    """The public host allows the pages and points at the sitemap; the operations host asks to be left alone
    (its pages are the public host's, and its console, admin and API are nobody's to index)."""
    if ops_host:
        return b"User-agent: *\nDisallow: /\n"
    lines = ["User-agent: *", "Disallow: /admin/", "Disallow: /ops/", "Disallow: /api/", "Allow: /", "",
             f"Sitemap: {absolute('/sitemap.xml')}", ""]
    return "\n".join(lines).encode()


def sitemap(ix: Index) -> bytes:
    def url(path: str, lastmod: str = "") -> str:
        mod = f"<lastmod>{escape(lastmod)}</lastmod>" if lastmod else ""
        return f"<url><loc>{escape(absolute(path))}</loc>{mod}</url>"

    rows = [url("/", created_at(ix.version)), url("/about")]
    for b in ix.branch_order:
        rows.append(url(path_of("branch", b)))
        rows.extend(url(path_of("event", e)) for e in ix.by_branch[b])
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(rows) + "\n</urlset>\n").encode()


def feed(ix: Index) -> bytes:
    """An Atom feed of the events added in recent releases. Says what it is: when each reached readers."""
    items = history(ix)
    name = settings.SITE_NAME
    updated = items[0]["updated"] if items else created_at(ix.version)
    head = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{escape(name)}: events added</title>",
        f"<subtitle>Events added to the timeline, newest release first; each entry's date is when its release was published, not when the event happened.</subtitle>",
        f"<id>{escape(absolute('/feed.xml'))}</id>",
        f'<link rel="self" type="application/atom+xml" href={quoteattr(absolute("/feed.xml"))}/>',
        f'<link rel="alternate" type="text/html" href={quoteattr(absolute("/"))}/>',
        f"<updated>{escape(updated or '1970-01-01T00:00:00+00:00')}</updated>",
        f"<author><name>{escape(name)}</name></author>",
    ]
    body = []
    for it in items:
        e = ix.events[it["id"]]
        branch = ix.branches[e["branch"]]["name"]
        link = absolute(path_of("event", it["id"]))
        summary = f"{e.get('when', '')} · {branch}. {describe(e.get('text', ''), 400)}"
        body.append("<entry>"
                    f"<title>{escape(e['title'])}</title>"
                    f'<link rel="alternate" type="text/html" href={quoteattr(link)}/>'
                    f"<id>{escape(link)}</id>"
                    f"<updated>{escape(it['updated'])}</updated>"
                    f"<category term={quoteattr(e['branch'])} label={quoteattr(branch)}/>"
                    f"<summary>{escape(summary)}</summary>"
                    "</entry>")
    return ("\n".join(head + body + ["</feed>", ""])).encode()

"""The public page and the public pages around it, served by the web process until a CDN serves the releases bucket
(docs/adr/0024-the-app-serves-the-page.md, docs/adr/0058-entry-pages-and-compression.md).

`/` is the latest release's built page (`releases/<version>/timeline.html`, written by `publish` after its gates), read
from the releases store and kept in memory by version: the pointer is re-read at most every POINTER_TTL seconds, so a
publish (or a rollback) reaches readers within a minute without a deploy, and the database is never in the page's
path (ADR 0001). The page is about 5.5 MB of text, so it is sent gzip to any client that accepts it, compressed once
per release and process, not per request.

From the same release's `content.json` (read on first need, then kept): one page per event (`/e/<slug>`) and branch
(`/b/<slug>`) that a search engine can index and a shared link can preview (infra/pages.py), `/about`, `/sitemap.xml`
and `/feed.xml` (infra/feeds.py); `/robots.txt` keeps crawlers to the public host. A release's pieces are dropped
together when `latest` moves on, and a store that can't be read keeps serving what is in memory.

The page loads `images/…` and `outlines.js` next to itself; those are inputs kept in the repository (`site/`), so they
are served from the slug. So are the brand files (`site/brand/`, drawn by scripts/build_brand.py: the favicons, app
icons, web manifest and link-preview image; docs/adr/0034-brand-assets.md), at the root of every host, since browsers
ask for /favicon.ico there whatever the page says. Responses carry Cache-Control, so a CDN put in front later caches
them. Only these public, secret-free responses are compressed: the admin, the console and the API, which carry CSRF
tokens and secrets, never are (BREACH).
"""

import gzip
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path

from django.conf import settings
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseNotModified,
    HttpResponsePermanentRedirect,
)
from django.template.loader import render_to_string
from django.views.decorators.http import require_safe
from django.views.static import serve

from . import feeds, pages, storage

log = logging.getLogger(__name__)

POINTER_TTL = 60  # seconds between reads of releases/latest.json
PAGE_MAX_AGE = 300  # browsers and a CDN may keep the page (and the entry pages, the sitemap and the feed) this long
ASSET_MAX_AGE = 86400  # images, outlines.js and the brand files change only with a deploy
GZIP_LEVEL = 9  # once per release and process, so the smallest output is worth the second it takes on the page
GZIP_MIN_BYTES = 1024  # smaller bodies aren't worth a Content-Encoding
# What the entry pages, the about page, the sitemap and the feed are made with, besides the release: it goes into their
# ETags, so a deploy that changes a template or this code isn't answered 304 until the next publish.
_HERE = Path(__file__).resolve().parent
BUILD_TAG = hashlib.sha256(b"".join(p.read_bytes() for p in [
    _HERE / "site.py", _HERE / "pages.py", _HERE / "feeds.py", *sorted((_HERE / "templates" / "infra").glob("*.html"))])).hexdigest()[:8]
RENDERED_KEEP = 400  # entry pages kept rendered per process (each about 10–40 KB, and its gzip)
# The brand files served at the root, with the type each is sent as (mimetypes doesn't know .webmanifest, and
# guesses image/vnd.microsoft.icon for .ico, which some browsers ignore). Nothing else in site/brand/ is served.
BRAND_FILES = {
    "favicon.ico": "image/x-icon",
    "favicon.svg": "image/svg+xml",
    "favicon-32.png": "image/png",
    "apple-touch-icon.png": "image/png",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "og-image.png": "image/png",
    "site.webmanifest": "application/manifest+json",
}


class _Body:
    """One response body and, made on first need and then kept, its gzip. gzip's mtime is 0, so the same bytes
    compress to the same bytes."""

    __slots__ = ("raw", "_gz", "_lock")

    def __init__(self, raw: bytes):
        self.raw, self._gz, self._lock = raw, None, threading.Lock()

    def gz(self) -> bytes | None:
        if len(self.raw) < GZIP_MIN_BYTES:
            return None
        if self._gz is None:
            with self._lock:
                if self._gz is None:
                    self._gz = gzip.compress(self.raw, GZIP_LEVEL, mtime=0)
        return self._gz


class _Release:
    """What this process holds of one release: its page, and (built on first need) the snapshot's index, the
    rendered entry pages, the sitemap and the feed. Dropped whole when `latest` moves on."""

    def __init__(self, version: str, page: bytes, fallback: "pages.Index | None" = None):
        self.version, self.page = version, _Body(page)
        self.fallback = fallback  # the previous release's index, used only while this one's can't be read
        self._index: pages.Index | None = None
        self._index_failed = 0.0
        self.rendered: OrderedDict[str, _Body] = OrderedDict()
        self.extras: dict[str, _Body] = {}
        self.lock = threading.Lock()

    def index(self) -> "pages.Index | None":
        """The snapshot's index, read once. A store that can't be read leaves the previous release's index in use
        (or None) and is asked again after POINTER_TTL, not on every request."""
        if self._index is not None:
            return self._index
        with self.lock:
            if self._index is not None:
                return self._index
            if time.monotonic() - self._index_failed < POINTER_TTL and self._index_failed:
                return self.fallback
            try:
                content = storage.read(storage.RELEASES, storage.release_key(self.version, "content.json"))
                self._index = pages.Index(self.version, json.loads(content))
                self.fallback = None
            except Exception:  # noqa: BLE001 — a store hiccup must not take the pages down
                log.warning("content.json of %s could not be read; serving %s", self.version,
                            self.fallback.version if self.fallback else "nothing", exc_info=True)
                self._index_failed = time.monotonic()
                return self.fallback
            return self._index

    def cached(self, key: str, make) -> _Body:
        """A rendered body by key (an entry page: kept up to RENDERED_KEEP, least recently used first out)."""
        with self.lock:
            body = self.rendered.get(key)
            if body is not None:
                self.rendered.move_to_end(key)
                return body
        body = _Body(make())
        with self.lock:
            self.rendered[key] = body
            while len(self.rendered) > RENDERED_KEEP:
                self.rendered.popitem(last=False)
        return body

    def extra(self, key: str, make) -> _Body:
        """A body made once per release (the sitemap, the feed, the about page)."""
        with self.lock:
            body = self.extras.get(key)
        if body is None:
            body = _Body(make())
            with self.lock:
                body = self.extras.setdefault(key, body)
        return body


_lock = threading.Lock()
_cache: dict = {}


def reset():
    """Forget the cached release (tests)."""
    with _lock:
        _cache.clear()
    feeds.reset()


def current() -> _Release | None:
    """The release `latest` points at, or None before the first publish. The pointer is read at most every
    POINTER_TTL seconds; a store that can't be read keeps serving the release already in memory, and a new version
    whose page can't be read leaves the old one in place until the next try."""
    now = time.monotonic()
    with _lock:
        rel = _cache.get("release")
        if rel is not None and now - _cache["checked"] < POINTER_TTL:
            return rel
    try:
        pointer = storage.read_pointer()
        if not pointer:
            return None
        if rel is None or pointer["version"] != rel.version:
            page = storage.read(storage.RELEASES, storage.release_key(pointer["version"], "timeline.html"))
            rel = _Release(pointer["version"], page, fallback=(rel._index or rel.fallback) if rel else None)
    except Exception:  # noqa: BLE001 — a store hiccup must not take the page down
        if rel is None:
            raise
        log.warning("the releases store could not be read; serving %s", rel.version, exc_info=True)
    with _lock:
        _cache.update(checked=now, release=rel)
    return rel


def latest_page() -> tuple[str | None, bytes | None]:
    """(version, page) of the release `latest` points at, or (None, None) before the first publish."""
    rel = current()
    return (rel.version, rel.page.raw) if rel else (None, None)


# ---------- responses ----------

def accepts_gzip(request) -> bool:
    """Whether Accept-Encoding allows gzip: named (or x-gzip, or *) with a q above 0, and not refused by name."""
    named, star = None, None
    for part in request.headers.get("Accept-Encoding", "").split(","):
        coding, _, params = part.strip().partition(";")
        q = 1.0
        for p in params.split(";"):
            k, _, v = p.strip().partition("=")
            if k.strip().lower() == "q":
                try:
                    q = float(v)
                except ValueError:
                    q = 0.0
        coding = coding.strip().lower()
        if coding in ("gzip", "x-gzip"):
            named = max(named or 0.0, q)
        elif coding == "*":
            star = q
    if named is not None:
        return named > 0
    return bool(star and star > 0)


def _matches(header: str, tags: set[str]) -> bool:
    if header.strip() == "*":
        return True
    return any(t.strip().removeprefix("W/") in tags for t in header.split(","))


def ops_host(request) -> bool:
    """The operations host (settings.OPS_HOSTS): it answers the public routes too, but they are the public host's
    to be indexed."""
    return request.get_host().split(":")[0] in (getattr(settings, "OPS_HOSTS", None) or [])


def respond(request, body: _Body, *, etag: str, content_type: str, max_age: int = PAGE_MAX_AGE, status: int = 200,
            release: str | None = None, compress: bool = True) -> HttpResponse:
    """A public response, gzip when the client accepts it and the body is worth it. Each encoding has its own ETag
    (`"<tag>"`, `"<tag>-gzip"`) and either one in If-None-Match is a 304, since both are the same version. Only
    public, secret-free bodies come here: the admin, the console and the API never do (BREACH)."""
    gz = body.gz() if compress and status == 200 and accepts_gzip(request) else None
    tags = {f'"{etag}"', f'"{etag}-gzip"'}
    tag = f'"{etag}-gzip"' if gz is not None else f'"{etag}"'
    if status == 200 and _matches(request.headers.get("If-None-Match", ""), tags):
        response = HttpResponseNotModified()
    else:
        data = gz if gz is not None else body.raw
        response = HttpResponse(b"" if request.method == "HEAD" else data, content_type=content_type, status=status)
        response["Content-Length"] = str(len(data))
        if gz is not None:
            response["Content-Encoding"] = "gzip"
    if status == 200:
        response["ETag"] = tag
    if compress:
        response["Vary"] = "Accept-Encoding"
    response["Cache-Control"] = f"public, max-age={max_age}"
    if release:
        response["X-Release"] = release
    if ops_host(request):
        response["X-Robots-Tag"] = "noindex"
    return response


def _unpublished():
    return HttpResponse("Nothing is published yet.", status=503, content_type="text/plain; charset=utf-8")


@require_safe
def home(request):
    rel = current()
    if rel is None:
        return _unpublished()
    return respond(request, rel.page, etag=rel.version, content_type="text/html; charset=utf-8", release=rel.version)


# ---------- entry pages, about, sitemap, feed, robots (infra/pages.py, infra/feeds.py) ----------

def _try_later():
    r = HttpResponse("The entries can't be read just now; try again in a minute.", status=503, content_type="text/plain; charset=utf-8")
    r["Retry-After"] = str(POINTER_TTL)
    return r


def _index_or_503(request):
    rel = current()
    if rel is None:
        return None, None, _unpublished()
    ix = rel.index()
    if ix is None:
        return rel, None, _try_later()
    return rel, ix, None


def _release_file_view(request, name: str, make, content_type: str):
    """The sitemap or the feed: made once per release from its index and the releases' manifests and change reports.
    A store that fails while they are read gives a 503, and nothing is kept."""
    rel, ix, error = _index_or_503(request)
    if error:
        return error
    try:
        body = rel.extra(f"{name}:{ix.version}", lambda: make(ix))
    except Exception:  # noqa: BLE001 — a store hiccup: try again later, keep nothing
        log.warning("the %s of %s could not be made", name, ix.version, exc_info=True)
        return _try_later()
    return respond(request, body, etag=f"{ix.version}-{BUILD_TAG}-{name}", content_type=content_type, release=ix.version)


def _missing(request, rel, heading: str, message: str):
    html = render_to_string("infra/missing.html", {"heading": heading, "message": message, "site_name": settings.SITE_NAME})
    return respond(request, _Body(html.encode()), etag="missing", content_type="text/html; charset=utf-8", status=404,
                   release=rel.version if rel else None)


def _entry(request, slug: str, kind: str):
    rel, ix, error = _index_or_503(request)
    if error:
        return error
    actual = ix.kind_of(slug)
    if actual is None and ix.kind_of(slug.lower()):
        return HttpResponsePermanentRedirect(pages.path_of(ix.kind_of(slug.lower()), slug.lower()))
    if actual is None:
        what = "event" if kind == "event" else "branch"
        return _missing(request, rel, f"No {what} by that name", f"The current release has no {what} called “{slug}”.")
    if actual != kind:
        return HttpResponsePermanentRedirect(pages.path_of(actual, slug))

    def make():
        ctx = pages.event_context(ix, slug) if kind == "event" else pages.branch_context(ix, slug)
        return render_to_string("infra/entry.html", ctx).encode()

    body = rel.cached(f"{ix.version}:{kind}:{slug}", make)
    return respond(request, body, etag=f"{ix.version}-{BUILD_TAG}-{kind[0]}", content_type="text/html; charset=utf-8", release=ix.version)


SLUG = r"[^/]{1,200}"  # anything one segment long, so a mistyped link still gets the helpful 404 below


@require_safe
def event_page(request, slug):
    return _entry(request, slug, "event")


@require_safe
def branch_page(request, slug):
    return _entry(request, slug, "branch")


@require_safe
def about(request):
    rel = current()
    ix = rel.index() if rel else None

    def make():
        ctx = {"site_name": settings.SITE_NAME, "canonical": pages.absolute("/about"), "og_image": pages.absolute("/og-image.png"),
               "version": ix.version if ix else "", "counts": {"branches": len(ix.branches), "events": len(ix.events)} if ix else None}
        return render_to_string("infra/about.html", ctx).encode()

    if rel is None or ix is None:
        return respond(request, _Body(make()), etag=f"{BUILD_TAG}-about-unpublished", content_type="text/html; charset=utf-8")
    return respond(request, rel.extra(f"about:{ix.version}", make), etag=f"{ix.version}-{BUILD_TAG}-about", content_type="text/html; charset=utf-8",
                   release=ix.version)


@require_safe
def sitemap(request):
    return _release_file_view(request, "sitemap", feeds.sitemap, "application/xml; charset=utf-8")


@require_safe
def feed(request):
    return _release_file_view(request, "feed", feeds.feed, "application/atom+xml; charset=utf-8")


@require_safe
def robots(request):
    on_ops = ops_host(request)
    body = _Body(feeds.robots(on_ops))
    return respond(request, body, etag="robots-ops" if on_ops else "robots", content_type="text/plain; charset=utf-8",
                   max_age=ASSET_MAX_AGE, compress=False)


# ---------- files from the slug ----------

_files: dict[str, tuple[str, _Body]] = {}


@require_safe
def outlines(request):
    """outlines.js (1.5 MB of text), read once per process and sent gzip when accepted; it changes only with a
    deploy, so its ETag is its hash."""
    with _lock:
        held = _files.get("outlines.js")
    if held is None:
        raw = (settings.SITE_DIR / "outlines.js").read_bytes()
        held = (hashlib.sha256(raw).hexdigest()[:20], _Body(raw))
        with _lock:
            _files["outlines.js"] = held
    tag, body = held
    return respond(request, body, etag=tag, content_type="text/javascript; charset=utf-8", max_age=ASSET_MAX_AGE)


def _asset(request, path, root):
    response = serve(request, path, document_root=root)  # refuses paths outside root
    response["Cache-Control"] = f"public, max-age={ASSET_MAX_AGE}"
    return response


@require_safe
def image(request, path):
    return _asset(request, path, settings.SITE_DIR / "images")


@require_safe
def brand(request, name):
    if name not in BRAND_FILES:
        raise Http404("no such file")
    response = _asset(request, name, settings.SITE_DIR / "brand")
    response["Content-Type"] = BRAND_FILES[name]
    return response


class WwwRedirect:
    """www.<host> → https://<host>, permanently, when both are allowed hosts (one name for the page)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(":")[0]
        if host.startswith("www.") and host[4:] in settings.ALLOWED_HOSTS:
            return HttpResponsePermanentRedirect(f"https://{host[4:]}{request.get_full_path()}")
        return self.get_response(request)

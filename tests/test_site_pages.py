"""The public pages around the timeline, from the releases store only: `/` and outlines.js sent gzip, compressed once
per release; one page per event and branch; /about, /robots.txt, /sitemap.xml and /feed.xml; and the operations host
kept out of search engines (docs/adr/0058-entry-pages-and-compression.md). No database read: the store is
a temporary directory (tests/runner.py)."""

import gzip
import json
import re
import xml.etree.ElementTree as ET
from unittest import mock

from django.conf import settings
from django.test import TestCase, override_settings

from infra import feeds, site, storage
from publish import changes
from publish.content import dumps

from .fixtures import small
from .runner import FreshStorage

PAGE = b"<!doctype html><title>the timeline</title>" + b"<p>braided branches</p>" * 4000
ATOM = {"a": "http://www.w3.org/2005/Atom"}


def put_release(version, content, *, previous=None, previous_content=None, created_at="2026-12-16T09:00:00+00:00", page=PAGE):
    """A release as publish writes it (the files the public pages read), and `latest` pointed at it."""
    def w(name, data):
        storage.write(storage.RELEASES, storage.release_key(version, name), data)

    w("content.json", dumps(content).encode())
    w("manifest.json", json.dumps({"version": version, "created_at": created_at, "previous": previous}).encode())
    w("changes.json", changes.to_json(changes.report(previous_content, content, from_version=previous, to_version=version)))
    w("timeline.html", page)
    storage.write_pointer({"version": version})


class Base(FreshStorage, TestCase):
    def setUp(self):
        super().setUp()
        site.reset()
        self.addCleanup(site.reset)


class CompressionTests(Base):
    def test_the_page_is_gzip_when_accepted_with_its_own_etag(self):
        put_release("2026.12.16.1", small())
        plain = self.client.get("/")
        self.assertEqual((plain.status_code, plain.content, plain.get("Content-Encoding")), (200, PAGE, None))
        self.assertEqual(plain["ETag"], '"2026.12.16.1"', "the identity ETag is the version, as before")
        self.assertEqual(plain["Vary"], "Accept-Encoding")
        self.assertEqual(plain["Content-Length"], str(len(PAGE)))
        z = self.client.get("/", HTTP_ACCEPT_ENCODING="gzip, deflate, br")
        self.assertEqual((z["Content-Encoding"], z["ETag"], z["Vary"]), ("gzip", '"2026.12.16.1-gzip"', "Accept-Encoding"))
        self.assertEqual(gzip.decompress(z.content), PAGE)
        self.assertLess(len(z.content), len(PAGE) / 10)
        self.assertEqual(z["Content-Length"], str(len(z.content)))
        self.assertEqual(z["X-Release"], "2026.12.16.1")
        for tag in ('"2026.12.16.1"', '"2026.12.16.1-gzip"', 'W/"2026.12.16.1-gzip"', '"x", "2026.12.16.1"'):
            for enc in ("gzip", ""):
                r = self.client.get("/", HTTP_IF_NONE_MATCH=tag, HTTP_ACCEPT_ENCODING=enc)
                self.assertEqual(r.status_code, 304, (tag, enc))
        self.assertEqual(self.client.get("/", HTTP_IF_NONE_MATCH='"2026.12.15.1"').status_code, 200)

    def test_accept_encoding_is_read_properly(self):
        put_release("2026.12.16.1", small())
        for header, encoded in (("gzip;q=0", False), ("br, gzip;q=0", False), ("*", True), ("*;q=0", False), ("identity", False),
                                ("GZIP;q=0.5", True), ("x-gzip", True), ("*, gzip;q=0", False), ("", False), ("gzip;q=bad", False)):
            r = self.client.get("/", HTTP_ACCEPT_ENCODING=header)
            self.assertEqual(r.get("Content-Encoding") == "gzip", encoded, header)

    def test_compressed_once_per_release_not_per_request(self):
        put_release("2026.12.16.1", small())
        with mock.patch("infra.site.gzip.compress", wraps=gzip.compress) as compress:
            for _ in range(5):
                self.client.get("/", HTTP_ACCEPT_ENCODING="gzip")
        self.assertEqual(compress.call_count, 1)

    def test_head_sends_the_length_and_no_body(self):
        put_release("2026.12.16.1", small())
        r = self.client.head("/", HTTP_ACCEPT_ENCODING="gzip")
        get = self.client.get("/", HTTP_ACCEPT_ENCODING="gzip")
        self.assertEqual((r.status_code, r.content, r["Content-Length"], r["ETag"]), (200, b"", get["Content-Length"], get["ETag"]))
        self.assertEqual(self.client.post("/").status_code, 405)

    def test_outlines_js_is_gzip_too(self):
        r = self.client.get("/outlines.js", HTTP_ACCEPT_ENCODING="gzip")
        self.assertEqual((r.status_code, r["Content-Encoding"]), (200, "gzip"))
        self.assertEqual(gzip.decompress(r.content), (settings.SITE_DIR / "outlines.js").read_bytes())
        self.assertIn("max-age=86400", r["Cache-Control"])
        self.assertEqual(self.client.get("/outlines.js", HTTP_IF_NONE_MATCH=r["ETag"]).status_code, 304)

    def test_the_admin_and_the_api_are_never_compressed(self):
        """They carry CSRF tokens and secrets: compressing them beside attacker-chosen text leaks them (BREACH)."""
        for path in ("/admin/login/", "/api/agent/tasks/claim", "/ops/"):
            r = self.client.get(path, HTTP_ACCEPT_ENCODING="gzip")
            self.assertNotIn("Content-Encoding", r, path)


class EntryPageTests(Base):
    def setUp(self):
        super().setUp()
        c = small()
        c["events"][0]["singleSource"] = True
        put_release("2026.12.16.1", c)

    def get(self, path, **kw):
        r = self.client.get(path, **kw)
        return r, r.content.decode()

    def test_an_event_page(self):
        r, html = self.get("/e/an-caesar-assassinated")
        self.assertEqual((r.status_code, r["Content-Type"], r["X-Release"]), (200, "text/html; charset=utf-8", "2026.12.16.1"))
        self.assertIn("<h1>Julius Caesar assassinated</h1>", html)
        self.assertIn("15 March 44 BCE", html)
        self.assertIn("Senators stabbed Caesar in the Theatre of Pompey.", html)
        self.assertIn("<h2>Why it matters</h2>", html)
        self.assertIn("It ended the Republic in all but name.", html)
        self.assertIn('<a href="/e/un-charter">UN Charter signed</a>', html, "a connection, linked to its page")
        self.assertIn("A later attempt to bind power by law", html)
        self.assertIn("<b>Single source</b>Everything here rests on one independent source so far.", html)
        body = html.split("</head>", 1)[1]
        self.assertEqual(body.count("https://en.wikipedia.org/wiki/Assassination_of_Julius_Caesar\""), 1, "each source once")
        self.assertIn('<a href="https://www.britannica.com/story/beware-the-ides-of-march" rel="noopener noreferrer">Ides of March</a>', html)
        self.assertIn('<span class="dom">britannica.com</span> <span class="kind">Encyclopedia</span>', html)
        self.assertIn('href="/#an-caesar-assassinated"', html, "into the timeline, by the hash the page opens")
        self.assertIn('<a class="chip" href="/b/roman-republic">Roman Republic</a>', html)
        self.assertIn('rel="prev"', html, "the Punic Wars come before it on the branch")
        self.assertIn('href="/e/an-punic-wars"', html)
        self.assertNotIn('rel="next"', html)
        self.assertIn('<li aria-current="page"><strong>Julius Caesar assassinated</strong>', html)
        self.assertLess(html.index("Punic Wars</a>"), html.index("<strong>Julius Caesar assassinated</strong>"), "the branch's events by year")
        self.assertIn("Where: Theatre of Pompey, Rome", html)
        self.assertNotIn("<script>", html.replace('<script type="application/ld+json">', ""), "no JavaScript")

    def test_the_head_says_what_the_entry_is(self):
        _, html = self.get("/e/un-charter")
        head = html.split("</head>", 1)[0]
        base = settings.PUBLIC_SITE_URL
        for tag in (f'<link rel="canonical" href="{base}/e/un-charter">', '<meta name="description" content="Fifty nations signed in San Francisco.">',
                    '<meta property="og:type" content="article">', '<meta property="og:title" content="UN Charter signed">',
                    f'<meta property="og:url" content="{base}/e/un-charter">', f'<meta property="og:image" content="{base}/images/un-charter.jpg">',
                    f'<meta property="og:site_name" content="{settings.SITE_NAME}">', f"<title>UN Charter signed (June 26, 1945) · United Nations — {settings.SITE_NAME}</title>"):
            self.assertIn(tag, head)
        ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', head).group(1))
        self.assertEqual((ld["@type"], ld["headline"], ld["url"]), ("Article", "UN Charter signed", f"{base}/e/un-charter"))
        self.assertEqual(ld["citation"], [{"@type": "CreativeWork", "name": "UN Charter", "url": "https://www.un.org/en/about-us/un-charter"}])
        self.assertNotIn("datePublished", ld, "nothing the content doesn't hold")
        self.assertIn('<img src="/images/un-charter.jpg" alt="Signing" width="480" height="300"', html)
        self.assertIn("UN Photo, 1945 · PD-US", html)
        self.assertIn('Connects with <a class="chip" href="/b/roman-republic">Roman Republic</a>', html)

    def test_a_branch_page(self):
        r, html = self.get("/b/roman-republic")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<h1>Roman Republic</h1>", html)
        self.assertIn("509 BCE – 27 BCE", html)
        self.assertIn('<span class="chip">Europe</span>', html)
        self.assertIn("<h2>Origins</h2>", html)
        self.assertIn('<span class="sub">Successor to</span><a href="/b/roman-kingdom">Roman Kingdom</a>', html)
        self.assertIn('<a href="/b/un">United Nations</a>', html, "a connection to a branch")
        self.assertLess(html.index('href="/e/an-punic-wars"'), html.index('href="/e/an-caesar-assassinated"'))
        self.assertIn("https://www.si.edu/roman-republic", html, "why-it-matters sources are listed")
        self.assertIn("October 24, 1945 – present", self.get("/b/un")[1])
        kingdom = self.get("/b/roman-kingdom")[1]
        self.assertIn("<h2>Became / merged into</h2>", kingdom)
        self.assertIn("https://www.britannica.com/place/Rome", kingdom, "and the origin's")

    def test_everything_is_escaped(self):
        c = small()
        c["events"][1]["title"] = '<script>alert("x")</script> & Carthage'
        c["events"][1]["text"] = "</script><img src=x onerror=alert(1)>"
        c["events"][1]["cites"][0] = {"t": '"><b>bold</b>', "u": "https://example.org/?a=1&b=<2>"}
        put_release("2026.12.16.2", c)
        site.reset()
        _, html = self.get("/e/an-punic-wars")
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<b>bold</b>", html)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; Carthage", html)
        self.assertIn('href="https://example.org/?a=1&amp;b=&lt;2&gt;"', html)
        ld = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
        self.assertNotIn("<", ld)
        self.assertEqual(json.loads(ld)["headline"], '<script>alert("x")</script> & Carthage')

    def test_a_sensitive_picture_is_not_shown(self):
        c = small()
        c["events"][2]["images"][0]["sensitive"] = True
        put_release("2026.12.16.2", c)
        site.reset()
        _, html = self.get("/e/un-charter")
        self.assertNotIn("<img", html)
        self.assertNotIn("/images/un-charter.jpg", html, "not even as the preview image")
        self.assertIn("may be disturbing", html)
        self.assertIn('<a href="https://commons.wikimedia.org/wiki/File:UN_Charter.jpg"', html)

    def test_a_slug_not_in_the_release(self):
        for path in ("/e/no-such-event", "/b/no-such-branch", "/e/<script>"):
            r, html = self.get(path)
            self.assertEqual(r.status_code, 404, path)
            self.assertIn('<a class="cta" href="/">Go to the timeline</a>', html)
            self.assertIn('<meta name="robots" content="noindex">', html)
        self.assertIn("&lt;script&gt;", self.get("/e/<script>")[1])
        for path, to in (("/e/roman-republic", "/b/roman-republic"), ("/b/un-charter", "/e/un-charter"), ("/e/UN-Charter", "/e/un-charter")):
            r = self.client.get(path)
            self.assertEqual((r.status_code, r["Location"]), (301, to), path)

    def test_pages_are_rendered_once_and_compressed(self):
        with mock.patch("infra.site.render_to_string", wraps=site.render_to_string) as render:
            a = self.client.get("/e/un-charter", HTTP_ACCEPT_ENCODING="gzip")
            b = self.client.get("/e/un-charter")
        self.assertEqual(render.call_count, 1)
        self.assertEqual(gzip.decompress(a.content), b.content)
        self.assertEqual(self.client.get("/e/un-charter", HTTP_IF_NONE_MATCH=a["ETag"]).status_code, 304)
        with mock.patch.object(site, "BUILD_TAG", "another"):  # a deploy changed a template: the same release's pages are new
            self.assertEqual(self.client.get("/e/un-charter", HTTP_IF_NONE_MATCH=a["ETag"]).status_code, 200)

    def test_nothing_published(self):
        site.reset()
        storage.delete(storage.RELEASES, storage.POINTER)
        for path in ("/e/un-charter", "/sitemap.xml", "/feed.xml"):
            self.assertEqual(self.client.get(path).status_code, 503, path)
        self.assertEqual(self.client.get("/about").status_code, 200)

    def test_a_store_hiccup_keeps_serving_what_is_in_memory(self):
        self.client.get("/e/un-charter")
        self.client.get("/")
        with mock.patch.object(site, "POINTER_TTL", 0), mock.patch("infra.storage.read", side_effect=OSError("down")), \
                mock.patch("infra.storage.read_pointer", side_effect=OSError("down")), self.assertLogs("infra.site", "WARNING"):
            self.assertEqual(self.client.get("/").status_code, 200)
            self.assertEqual(self.client.get("/b/un").status_code, 200, "the index is in memory")

    def test_a_new_release_whose_content_cant_be_read_serves_the_previous_one(self):
        self.client.get("/e/un-charter")
        c = small()
        c["events"][2]["title"] = "UN Charter signed in San Francisco"
        put_release("2026.12.16.2", c)
        real = storage.read

        def read(alias, key):
            if key.endswith("2026.12.16.2/content.json"):
                raise OSError("down")
            return real(alias, key)

        with mock.patch.object(site, "POINTER_TTL", 0), mock.patch("infra.storage.read", side_effect=read), self.assertLogs("infra.site", "WARNING"):
            r = self.client.get("/e/un-charter")
            self.assertEqual((r.status_code, r["X-Release"]), (200, "2026.12.16.1"))
            self.assertIn("<h1>UN Charter signed</h1>", r.content.decode())
            self.assertEqual(self.client.get("/")["X-Release"], "2026.12.16.2", "the new page itself was readable")
        site.current()._index_failed = 0
        with mock.patch.object(site, "POINTER_TTL", 0):
            self.assertIn("<h1>UN Charter signed in San Francisco</h1>", self.client.get("/e/un-charter").content.decode())


class AboutTests(Base):
    def test_the_about_page(self):
        put_release("2026.12.16.1", small())
        r = self.client.get("/about")
        html = r.content.decode()
        self.assertEqual(r.status_code, 200)
        self.assertIn("How entries are sourced, reviewed and corrected", html)
        self.assertIn("AI agents", html)
        self.assertIn("A draft is never published by the agent that wrote it.", html)
        self.assertIn("The current release, 2026.12.16.1, has 3 branches and 4 events.", html)
        self.assertIn(f'<link rel="canonical" href="{settings.PUBLIC_SITE_URL}/about">', html)


@override_settings(ALLOWED_HOSTS=["public.test", "data.public.test", "testserver"], OPS_HOSTS=["data.public.test"],
                   PUBLIC_SITE_URL="https://public.test")
class CrawlerTests(Base):
    def setUp(self):
        super().setUp()
        self.v1 = small()
        self.v1["events"] = self.v1["events"][:2]
        put_release("2026.12.14.1", self.v1, created_at="2026-12-14T09:00:00+00:00")
        self.v2 = small()
        self.v2["events"] = self.v2["events"][:3]  # adds un-charter
        put_release("2026.12.15.1", self.v2, previous="2026.12.14.1", previous_content=self.v1, created_at="2026-12-15T09:00:00+00:00")
        self.v3 = small()  # adds co-big-bang; retracts nothing
        put_release("2026.12.16.1", self.v3, previous="2026.12.15.1", previous_content=self.v2, created_at="2026-12-16T09:00:00+00:00")

    def test_robots_on_each_host(self):
        public = self.client.get("/robots.txt", HTTP_HOST="public.test").content.decode()
        for line in ("Disallow: /admin/", "Disallow: /ops/", "Disallow: /api/", "Allow: /", "Sitemap: https://public.test/sitemap.xml"):
            self.assertIn(line, public)
        ops = self.client.get("/robots.txt", HTTP_HOST="data.public.test")
        self.assertEqual(ops.content, b"User-agent: *\nDisallow: /\n", "the operations host is nobody's to index")

    def test_the_operations_host_says_noindex(self):
        for path in ("/", "/e/un-charter", "/b/un", "/about", "/sitemap.xml", "/feed.xml"):
            self.assertEqual(self.client.get(path, HTTP_HOST="data.public.test")["X-Robots-Tag"], "noindex", path)
            self.assertNotIn("X-Robots-Tag", self.client.get(path, HTTP_HOST="public.test"), path)
        html = self.client.get("/e/un-charter", HTTP_HOST="data.public.test").content.decode()
        self.assertIn('<link rel="canonical" href="https://public.test/e/un-charter">', html, "the canonical is always the public host")

    def test_the_sitemap_lists_every_page(self):
        r = self.client.get("/sitemap.xml", HTTP_HOST="public.test")
        self.assertEqual(r["Content-Type"], "application/xml; charset=utf-8")
        root = ET.fromstring(r.content)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [u.find("s:loc", ns).text for u in root.findall("s:url", ns)]
        expected = ["https://public.test/", "https://public.test/about"]
        for b in ("roman-kingdom", "roman-republic", "un"):
            expected.append(f"https://public.test/b/{b}")
        self.assertEqual(sorted(locs), sorted(expected + [f"https://public.test/e/{e['id']}" for e in self.v3["events"]]))
        mods = {u.find("s:loc", ns).text: u.find("s:lastmod", ns) for u in root.findall("s:url", ns)}
        self.assertEqual(mods["https://public.test/"].text, "2026-12-16T09:00:00+00:00", "the live release's own time")
        self.assertTrue(all(m is None for loc, m in mods.items() if loc != "https://public.test/"), "no invented dates")

    def test_the_feed_lists_what_recent_releases_added(self):
        r = self.client.get("/feed.xml", HTTP_HOST="public.test")
        self.assertEqual(r["Content-Type"], "application/atom+xml; charset=utf-8")
        root = ET.fromstring(r.content)
        entries = root.findall("a:entry", ATOM)
        got = [(e.find("a:title", ATOM).text, e.find("a:updated", ATOM).text, e.find("a:link", ATOM).get("href")) for e in entries]
        self.assertEqual(got, [("A deep-time date", "2026-12-16T09:00:00+00:00", "https://public.test/e/co-big-bang"),
                               ("UN Charter signed", "2026-12-15T09:00:00+00:00", "https://public.test/e/un-charter")],
                         "newest release first; the first release's content is not news")
        self.assertEqual(root.find("a:updated", ATOM).text, "2026-12-16T09:00:00+00:00")
        self.assertIn("not when the event happened", root.find("a:subtitle", ATOM).text)

    def test_the_feed_skips_what_the_live_release_no_longer_has_and_reads_each_release_once(self):
        v4 = small()
        v4["events"] = [e for e in v4["events"] if e["id"] != "un-charter"]
        put_release("2026.12.17.1", v4, previous="2026.12.16.1", previous_content=self.v3, created_at="2026-12-17T09:00:00+00:00")
        with mock.patch("infra.feeds.storage.read", wraps=storage.read) as read:
            titles = [e.find("a:title", ATOM).text for e in ET.fromstring(self.client.get("/feed.xml").content).findall("a:entry", ATOM)]
            first = read.call_count
            feeds.history(site.current().index())
        self.assertEqual(titles, ["A deep-time date"])
        self.assertEqual(read.call_count, first, "a release, once read, is kept")
        with mock.patch.object(feeds, "FEED_RELEASES", 1):
            self.assertEqual(feeds.history(site.current().index()), [], "the walk is bounded")

    def test_a_store_that_fails_during_the_walk_gives_a_503_and_keeps_nothing(self):
        site.current().index()
        with mock.patch("infra.feeds.storage.read", side_effect=OSError("down")), self.assertLogs("infra.site", "WARNING"):
            self.assertEqual(self.client.get("/feed.xml").status_code, 503)
        self.assertEqual(len(ET.fromstring(self.client.get("/feed.xml").content).findall("a:entry", ATOM)), 2, "made again once it answers")

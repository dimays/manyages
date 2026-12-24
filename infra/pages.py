"""One plain HTML page per published event (`/e/<slug>`) and branch (`/b/<slug>`), rendered from the live release's
snapshot, never from the database (docs/adr/0001, docs/adr/0058-entry-pages-and-compression.md).

The timeline is one canvas page: a search engine can't index its entries and a shared `/#<slug>` link previews as the
whole site. These pages give each entry an address that says what it is (title, description, Open Graph, JSON-LD),
readable with no JavaScript, and lead into the timeline at `/#<slug>`, the hash the page already opens.

`Index` is what a release's snapshot becomes in memory: the entries by id, each branch's events in the page's order
(by year, then the snapshot's order: site/template.html sorts the same way), and the reverse links the page draws
(branches that split off, predecessors). `entry_context()` and `branch_context()` turn an entry into the values the
templates in infra/templates/infra/ print; Django's autoescaping escapes every one of them, and the JSON-LD is
serialized with `<`, `>` and `&` escaped so no text can close its script element.
"""

import json
from urllib.parse import urlsplit

from django.conf import settings

# The page's regions and origin labels (site/template.html REGIONS and HOW_LABEL): words only, kept in step by hand.
REGIONS = {
    "cosmos": "Cosmos & Earth", "life": "Life", "humans": "Human origins", "global": "Ideas, technology & global institutions",
    "faiths": "Religions & philosophies", "culture": "Arts, culture & sport", "mideast": "Middle East, North Africa & Iran",
    "europe": "Europe", "africa": "Sub-Saharan Africa", "southasia": "South Asia", "eastasia": "East, Central & Southeast Asia",
    "americas": "The Americas", "oceania": "Oceania",
}
HOW_RANK = {"independence": 0, "split": 1, "successor": 2, "merger": 3, "conquest": 4, "peoples": 5, "context": 5, "ideas": 6, "reaction": 7}
HOW_LABEL = {"independence": "Independence from", "split": "Broke away from", "successor": "Successor to", "merger": "Formed by union of",
             "conquest": "Through conquest", "peoples": "Peoples and roots", "ideas": "Ideas it built on", "reaction": "In reaction to",
             "context": "Grew out of"}
KIND = {"primary": "Primary source", "textbook": "Open textbook", "paper": "Research paper", "museum": "Museum", "archive": "Archive",
        "reference": "Reference", "encyclopedia": "Encyclopedia", "news": "News", "data": "Data"}
SINGLE_SOURCE = "Everything here rests on one independent source so far."  # the panel's words (ADR 0018)
DESCRIPTION_CHARS = 200
# Keys the pages never print: dropped when a snapshot is indexed, to keep less per release in memory.
_DROP = ("imp",)


class Index:
    """A release's entries, as the pages need them. Built once per release, in each web process, on the first request
    for a page that needs it."""

    def __init__(self, version: str, content: dict):
        self.version = version
        self.branch_order = [b["id"] for b in content["branches"]]
        self.branches = {b["id"]: _slim(b) for b in content["branches"]}
        self.events = {}
        by_branch: dict[str, list] = {b: [] for b in self.branch_order}
        for n, e in enumerate(content["events"]):
            if e["branch"] not in self.branches:
                continue
            by_branch[e["branch"]].append((e["y"], n, e["id"]))
            self.events[e["id"]] = _slim(e)
        self.by_branch = {b: tuple(i for _, _, i in sorted(rows)) for b, rows in by_branch.items()}
        self.position = {i: n for ids in self.by_branch.values() for n, i in enumerate(ids)}
        self.children: dict[str, list[str]] = {}
        self.preds: dict[str, list[str]] = {}
        for b in self.branch_order:
            x = self.branches[b]
            for p in x.get("parents", []):
                if p in self.branches:
                    self.children.setdefault(p, []).append(b)
            for i in x.get("into", []):
                if i in self.branches:
                    self.preds.setdefault(i, []).append(b)

    def kind_of(self, slug: str) -> str | None:
        return "event" if slug in self.events else "branch" if slug in self.branches else None


def _slim(x: dict) -> dict:
    x = {k: v for k, v in x.items() if k not in _DROP}
    geo = x.pop("geo", None)
    if geo and geo.get("label"):
        x["where"] = geo["label"]
    return x


def path_of(kind: str, slug: str) -> str:
    return f"/{'e' if kind == 'event' else 'b'}/{slug}"


def absolute(path: str) -> str:
    return settings.PUBLIC_SITE_URL + path


def describe(text: str, limit: int = DESCRIPTION_CHARS) -> str:
    """The text, cut at a word under `limit` characters with an ellipsis: a meta description."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:—–- ")
    return cut + "…"


def domain(url: str) -> str:
    host = urlsplit(url).hostname or ""
    return host[4:] if host.startswith("www.") else host


def _kind(c: dict) -> str:
    k = c.get("k") or ("encyclopedia" if any(d in c["u"] for d in ("wikipedia.org", "britannica.com")) else "")
    return KIND.get(k, "")


def sources(*lists) -> list[dict]:
    """Citations as the panel lists them: in order, each URL once, with its publisher's domain and its kind."""
    seen, out = set(), []
    for cites in lists:
        for c in cites or ():
            if not c or c["u"] in seen or not c["u"].startswith("https://"):
                continue
            seen.add(c["u"])
            out.append({"title": c["t"], "url": c["u"], "domain": domain(c["u"]), "kind": _kind(c)})
    return out


def image(x: dict) -> dict | None:
    """The entry's first picture, ready to print, or None. A picture flagged sensitive is never shown here: these
    pages have no script to blur it behind a choice as the panel does (ADR 0048), so it is left out with a note and
    a link to its source page."""
    im = (x.get("images") or [None])[0]
    if not im:
        return None
    src = im.get("src", "")
    if src.startswith("images/") and ".." not in src:
        src = "/" + src
    elif not src.startswith("https://"):
        return None
    page = im.get("page", "") if str(im.get("page", "")).startswith("https://") else ""
    lic_url = im.get("licenseUrl", "") if str(im.get("licenseUrl", "")).startswith("https://") else ""
    return {"src": src, "absolute": absolute(src) if src.startswith("/") else src, "w": im.get("w"), "h": im.get("h"),
            "title": im.get("title", ""), "alt": im.get("alt") or im.get("title", ""), "credit": im.get("credit", ""),
            "license": im.get("license", ""), "license_url": lic_url, "page": page, "sensitive": bool(im.get("sensitive"))}


def _ref(ix: Index, slug: str) -> dict | None:
    """A link to another entry: its path, its title and its date."""
    if slug in ix.events:
        e = ix.events[slug]
        return {"href": path_of("event", slug), "title": e["title"], "when": e.get("when", ""), "branch": ix.branches[e["branch"]]["name"]}
    if slug in ix.branches:
        b = ix.branches[slug]
        return {"href": path_of("branch", slug), "title": b["name"], "when": span(b), "branch": ""}
    return None


def span(b: dict) -> str:
    return f"{b.get('startWhen', '')} – {'present' if b.get('end') is None else b.get('endWhen', '')}"


def _connections(ix: Index, x: dict) -> list[dict]:
    out = []
    for c in x.get("connections") or ():
        r = _ref(ix, c["id"])
        if r:
            out.append({**r, "note": c.get("note", "")})
    return out


def _branch_events(ix: Index, branch: str, current: str | None = None) -> list[dict]:
    return [{"href": path_of("event", i), "title": ix.events[i]["title"], "when": ix.events[i].get("when", ""), "current": i == current}
            for i in ix.by_branch.get(branch, ())]


def _json_ld(data: dict) -> str:
    """JSON for a <script type="application/ld+json">: nothing in it can end the element or start markup."""
    s = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _common(kind: str, slug: str, x: dict, title: str, text: str, img: dict | None) -> dict:
    path = path_of(kind, slug)
    og_image = img["absolute"] if img and not img["sensitive"] else absolute("/og-image.png")
    return {"kind": kind, "slug": slug, "title": title, "text": text, "description": describe(text), "canonical": absolute(path),
            "timeline": f"/#{slug}", "image": img, "og_image": og_image, "og_image_is_card": og_image == absolute("/og-image.png"),
            "why": x.get("why", ""), "where": x.get("where", ""), "site_name": settings.SITE_NAME}


def _ld(ctx: dict, about: str, cites: list[dict], part_of: dict | None) -> str:
    data = {"@context": "https://schema.org", "@type": "Article", "headline": ctx["title"], "description": ctx["description"],
            "url": ctx["canonical"], "mainEntityOfPage": ctx["canonical"], "about": {"@type": "Thing", "name": about},
            "publisher": {"@type": "Organization", "name": settings.SITE_NAME, "url": settings.PUBLIC_SITE_URL + "/"},
            "citation": [{"@type": "CreativeWork", "name": c["title"], "url": c["url"]} for c in cites]}
    if ctx["image"] and not ctx["image"]["sensitive"]:
        data["image"] = ctx["image"]["absolute"]
    if part_of:
        data["isPartOf"] = part_of
    return _json_ld(data)


def event_context(ix: Index, slug: str) -> dict:
    e = ix.events[slug]
    b = ix.branches[e["branch"]]
    ids = ix.by_branch[e["branch"]]
    n = ix.position[slug]
    ctx = _common("event", slug, e, e["title"], e.get("text", ""), image(e))
    cites = sources(e.get("cites"), e.get("whyCites"))
    ctx.update({
        "when": e.get("when", ""), "branch": {"href": path_of("branch", b["id"]), "name": b["name"], "span": span(b)},
        "link": _ref(ix, e["link"]) if e.get("link") in ix.branches else None, "connections": _connections(ix, e),
        "sources": cites, "single_source": bool(e.get("singleSource")), "single_source_note": SINGLE_SOURCE,
        "prev": _ref(ix, ids[n - 1]) if n > 0 else None, "next": _ref(ix, ids[n + 1]) if n + 1 < len(ids) else None,
        "events": _branch_events(ix, b["id"], slug), "page_title": f"{e['title']} ({e.get('when', '')}) · {b['name']}",
    })
    ctx["json_ld"] = _ld(ctx, e["title"], cites, {"@type": "CreativeWork", "name": b["name"], "url": absolute(path_of("branch", b["id"]))})
    return ctx


def branch_context(ix: Index, slug: str) -> dict:
    b = ix.branches[slug]
    ctx = _common("branch", slug, b, b["name"], b.get("text", ""), image(b))
    origin = b.get("origin") or {}
    links = sorted((ln for ln in origin.get("links", ()) if ln["id"] in ix.branches), key=lambda ln: HOW_RANK.get(ln.get("how"), 9))
    rows, last = [], None
    for ln in links:
        rows.append({"how": HOW_LABEL.get(ln.get("how"), "") if ln.get("how") != last else "", **_ref(ix, ln["id"]), "note": ln.get("note", "")})
        last = ln.get("how")
    linked = {ln["id"] for ln in links}
    preds = [p for p in dict.fromkeys([*b.get("parents", []), *ix.preds.get(slug, [])]) if p in ix.branches and p not in linked]
    succ = [i for i in b.get("into", []) if i in ix.branches]
    kids = [c for c in ix.children.get(slug, []) if c not in succ]
    cites = sources(b.get("cites"), origin.get("cites"), b.get("whyCites"))
    ctx.update({
        "when": span(b), "region": REGIONS.get(b.get("region"), ""),
        "origin": {"note": origin.get("note", ""), "links": rows} if origin else None,
        "grew_out_of": [_ref(ix, p) for p in preds], "grew_out_of_label": "Also grew out of" if origin else "Grew out of",
        "became": [_ref(ix, i) for i in succ], "split_off": [_ref(ix, c) for c in kids],
        "connections": _connections(ix, b), "sources": cites, "events": _branch_events(ix, slug),
        "page_title": f"{b['name']} ({span(b)})",
    })
    ctx["json_ld"] = _ld(ctx, b["name"], cites, None)
    return ctx

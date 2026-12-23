"""The site-wide corpus (ADR 0051): the topics a timeline of all history is expected to cover, from `allowed` sources
only. Wikidata class members above a sitelinks floor, and Wikipedia's Vital articles (wikitext links, through the
MediaWiki API). Britannica is `citation_only` and is never read. Deterministic: same answers, same corpus."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import rules
from .quiz import QID_RE, qid_of, title_of, year_of

LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")


@dataclass
class Topic:
    qid: str
    label: str
    group: str
    sitelinks: int = 0
    enwiki: str = ""
    start: float | None = None
    end: float | None = None
    parts: list = field(default_factory=list)
    subjects: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    vital_major: bool = False

    @property
    def major(self) -> bool:
        return self.vital_major or self.sitelinks >= rules.MAJOR_SITELINKS


def class_query(cls: str, floor: int, subclasses: bool) -> str:
    path = "wdt:P31/wdt:P279?" if subclasses else "wdt:P31"
    return (
        "SELECT ?item ?label ?sl ?art ?inc ?dis ?start ?end WHERE {"
        f" ?item {path} wd:{cls} ; wikibase:sitelinks ?sl . FILTER(?sl >= {floor})"
        ' ?item rdfs:label ?label FILTER(lang(?label) = "en")'
        " OPTIONAL { ?item wdt:P571 ?inc } OPTIONAL { ?item wdt:P576 ?dis }"
        " OPTIONAL { ?item wdt:P580 ?start } OPTIONAL { ?item wdt:P582 ?end }"
        " OPTIONAL { ?art schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> }"
        " } ORDER BY DESC(?sl) LIMIT 1500")


def details_query(qids: list[str]) -> str:
    """Sitelinks, label, article, dates, parts and subjects for topics known only by their QID (the vital articles)."""
    values = " ".join(f"wd:{q}" for q in qids)
    return (
        "SELECT ?item ?label ?sl ?art ?inc ?dis ?start ?end ?part ?subj WHERE {"
        f" VALUES ?item {{ {values} }} ?item wikibase:sitelinks ?sl ."
        ' OPTIONAL { ?item rdfs:label ?label FILTER(lang(?label) = "en") }'
        " OPTIONAL { ?item wdt:P571 ?inc } OPTIONAL { ?item wdt:P576 ?dis }"
        " OPTIONAL { ?item wdt:P580 ?start } OPTIONAL { ?item wdt:P582 ?end }"
        " OPTIONAL { VALUES ?pp { wdt:P527 wdt:P150 } ?item ?pp ?part }"
        " OPTIONAL { VALUES ?sp { wdt:P1269 wdt:P921 } ?item ?sp ?subj }"
        " OPTIONAL { ?art schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> } }")


def _v(row, k):
    return (row.get(k) or {}).get("value")


def merge_rows(rows: list[dict], group: str, source: str, into: dict[str, Topic]) -> None:
    """SPARQL rows → topics in `into` (by QID), keeping the first label, the most sitelinks and every source."""
    for r in rows:
        q = qid_of(_v(r, "item"))
        if not q:
            continue
        label = _v(r, "label") or ""
        t = into.get(q)
        if t is None:
            if not label or QID_RE.match(label):
                continue
            t = into[q] = Topic(q, label, group)
        try:
            t.sitelinks = max(t.sitelinks, int(_v(r, "sl") or 0))
        except ValueError:
            pass
        t.enwiki = t.enwiki or title_of(_v(r, "art"))
        s = year_of(_v(r, "inc")) or year_of(_v(r, "start"))
        e = year_of(_v(r, "dis")) or year_of(_v(r, "end"))
        if s is not None and (t.start is None or s < t.start):
            t.start = s
        if e is not None and (t.end is None or e > t.end):
            t.end = e
        for key, attr in (("part", "parts"), ("subj", "subjects")):
            x = qid_of(_v(r, key))
            if x and x not in getattr(t, attr):
                getattr(t, attr).append(x)
        if source not in t.sources:
            t.sources.append(source)


def vital_titles(wikitext: str, sections: tuple[str, ...] | None = None) -> list[str]:
    """Article links of a Vital articles page, in order, without namespaced links. With `sections`, only links under
    a level-2 heading whose name starts with one of them."""
    parts = re.split(r"^==([^=].*?)==\s*$", wikitext, flags=re.M)
    out = []
    for name, body in [("", parts[0])] + list(zip(parts[1::2], parts[2::2], strict=False)):
        if sections is not None and not any(re.sub(r"[^A-Za-z ]", "", name).strip().startswith(s) for s in sections):
            continue
        for m in LINK_RE.finditer(body):
            t = m.group(1).strip()
            if not t or ":" in t:
                continue
            t = t[:1].upper() + t[1:].replace("_", " ")
            if t not in out:
                out.append(t)
    return out


def cap(topics: dict[str, Topic]) -> list[Topic]:
    """Best known first (major first, then sitelinks, then QID), at most MAX_TOPICS."""
    ordered = sorted(topics.values(), key=lambda t: (not t.major, -t.sitelinks, int(t.qid[1:])))
    return ordered[: rules.MAX_TOPICS]


# ── network and rows ──

def collect(fetcher, *, counts=None, resolve=None) -> list[Topic]:
    """The corpus. `resolve(titles) -> {title: qid}` turns vital titles into QIDs: by default the `WikiTitle` cache and
    the MediaWiki API (`wikidata.resolve_titles`); the database-free dry run passes its own."""
    from ingest import wikidata

    topics: dict[str, Topic] = {}
    for group, classes in rules.CORPUS_CLASSES.items():
        for cls, floor, sub in classes:
            merge_rows(wikidata._sparql(fetcher, class_query(cls, floor, sub)), group, f"wikidata:{cls}", topics)
            if counts is not None:
                counts["sparql_queries"] += 1
    vital: dict[str, tuple[str, bool]] = {}  # title → (page, major)
    for page, major in rules.VITAL_PAGES:
        data = wikidata.api_get(fetcher, {"action": "parse", "page": page, "prop": "wikitext", "redirects": "1"})
        text = (data.get("parse") or {}).get("wikitext") or ""
        sections = rules.VITAL_LEVEL3_SECTIONS if page.endswith("Level 3") else None
        for t in vital_titles(text, sections):
            vital.setdefault(t, (page, major))
        if counts is not None:
            counts["vital_pages"] += 1
    qids = resolve(list(vital)) if resolve else wikidata.resolve_titles(fetcher, list(vital), counts=counts)
    by_qid: dict[str, tuple[str, bool]] = {}
    for title, (page, major) in vital.items():
        q = qids.get(title) or qids.get(title.replace("_", " "))
        if q:
            by_qid.setdefault(q, (page, major))
    todo = sorted(set(by_qid) | set(topics), key=lambda q: int(q[1:]))  # parts and subjects for every topic
    for i in range(0, len(todo), 100):
        batch = todo[i:i + 100]
        merge_rows(wikidata._sparql(fetcher, details_query(batch)), "vital", "", topics)
        if counts is not None:
            counts["sparql_queries"] += 1
    for q, (page, major) in by_qid.items():
        t = topics.get(q)
        if t is None:
            continue
        t.sources = [s for s in t.sources if s] + [f"vital:{page}"]
        t.vital_major = t.vital_major or major
    # A topic from both groups keeps its class group; a vital-only topic stays "vital".
    return cap(topics)


def save(topics: list[Topic], *, now) -> dict:
    from django.db import transaction

    from .models import CorpusTopic

    keep = {t.qid for t in topics}
    with transaction.atomic():
        gone, _ = CorpusTopic.objects.exclude(qid__in=keep).delete()
        for t in topics:
            CorpusTopic.objects.update_or_create(qid=t.qid, defaults=dict(
                label=t.label[:300], enwiki_title=t.enwiki[:300], group=t.group, major=t.major, sitelinks=t.sitelinks,
                start=t.start, end=t.end, parts=t.parts[:50], subjects=t.subjects[:5], sources=t.sources,
                corpus_version=rules.CORPUS_VERSION, refreshed_at=now))
    return {"topics": len(topics), "major": sum(t.major for t in topics), "removed": gone}


def run(ctx, *, now) -> dict:
    out = save(collect(ctx.fetcher, counts=ctx.counts), now=now)
    ctx.counts.update({k: v for k, v in out.items()})
    return out

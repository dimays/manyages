"""Grading the live release against the quizzes and the corpus (ADR 0051). Deterministic and local: the snapshot, the
quiz rows, the Wikipedia-title → QID cache and the stored judgments; no LLM. The pure functions take plain dicts so
they can be tested (and dry-run on a snapshot file) without a database."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import unquote

from . import rules

STOP = {"the", "of", "and", "a", "an", "in", "on", "at", "to", "for", "de", "la", "le", "du", "des", "von", "van", "first",
        "second", "third", "i", "ii", "iii"}
WORD_RE = re.compile(r"[a-z0-9]+")


def norm(text: str) -> str:
    """Lower case, no diacritics, punctuation as spaces, single spaces, padded: " charles de gaulle "."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()
    return " " + " ".join(WORD_RE.findall(t)) + " "


def words(text: str) -> set[str]:
    return {w for w in norm(text).split() if w not in STOP and len(w) > 1}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def wiki_title(url: str) -> str:
    if "wikipedia.org/wiki/" not in (url or ""):
        return ""
    t = unquote(url.split("/wiki/", 1)[1].split("#")[0]).replace("_", " ").strip()
    return t[:1].upper() + t[1:]


# ── the snapshot's index ──

@dataclass
class Doc:
    id: str
    branch: str          # the branch it belongs to (a branch's own entry: itself)
    is_branch: bool
    y: float | None
    end: float | None
    title: str
    text: str
    qids: set = field(default_factory=set)
    n: str = ""          # norm(title + text)
    tw: set = field(default_factory=set)  # title words


def titles_in(snapshot: dict) -> set[str]:
    """Every Wikipedia article title the snapshot links or cites: what needs a QID."""
    out = set()
    for e in snapshot.get("events", []) + snapshot.get("branches", []):
        for u in [e.get("link") or ""] + [c.get("u", "") for c in e.get("cites") or []]:
            if t := wiki_title(u):
                out.add(t)
    return out


def index(snapshot: dict, title_qids: dict[str, str]) -> dict:
    """→ {"docs": [Doc], "by_branch": {slug: [Doc]}, "children": {slug: [slugs]}, "by_qid": {qid: [Doc]}}."""
    docs = []
    for b in snapshot.get("branches", []):
        q = {title_qids.get(wiki_title(c.get("u", ""))) for c in b.get("cites") or []} - {None, ""}
        d = Doc(b["id"], b["id"], True, b.get("start"), b.get("end"), b.get("name", ""), b.get("text", ""), q)
        docs.append(d)
    for e in snapshot.get("events", []):
        urls = [e.get("link") or ""] + [c.get("u", "") for c in e.get("cites") or []]
        q = {title_qids.get(wiki_title(u)) for u in urls} - {None, ""}
        docs.append(Doc(e["id"], e["branch"], False, e.get("y"), e.get("end"), e.get("title", ""), e.get("text", ""), q))
    for d in docs:
        d.n = norm(d.title + " " + d.text)
        d.tw = words(d.title)
    by_branch, by_qid, children, by_word = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(set)
    for i, d in enumerate(docs):
        by_branch[d.branch].append(d)
        for q in d.qids:
            by_qid[q].append(d)
        for w in set(d.n.split()):
            by_word[w].add(i)
    for b in snapshot.get("branches", []):
        for p in b.get("parents") or []:
            children[p].append(b["id"])
    return {"docs": docs, "by_branch": by_branch, "by_qid": by_qid, "children": children, "by_word": by_word}


def naming(item: dict, idx: dict) -> list[Doc]:
    """The docs that name the item (label or an alias as a phrase), found through the word index."""
    hits = set()
    for n in names(item):
        ws = n.split()
        sets = sorted((idx["by_word"].get(w, set()) for w in ws), key=len)
        cand = set.intersection(*sets) if sets else set()
        hits |= {i for i in cand if n in idx["docs"][i].n}
    return [idx["docs"][i] for i in sorted(hits)]


def subtree(slug: str, children: dict) -> set[str]:
    out, todo = set(), [slug]
    while todo:
        s = todo.pop()
        if s not in out:
            out.add(s)
            todo += children.get(s, [])
    return out


# ── one item ──

def dated_kind(kind: str) -> bool:
    return kind == "event"


def date_ok(item: dict, d: Doc) -> bool:
    """The entry's span and the item's overlap, with the item's tolerance. Undated on either side: no evidence
    against it."""
    if item.get("start") is None or d.y is None:
        return True
    tol = rules.tolerance(item["start"])
    i0, i1 = item["start"], item.get("end") if item.get("end") is not None else item["start"]
    d0, d1 = d.y, d.end if d.end is not None else d.y
    return d1 >= i0 - tol and d0 <= i1 + tol


def names(item: dict) -> list[str]:
    """The label and aliases, normalized, long enough to be safe as a phrase; a trailing "(…)" dropped."""
    out = []
    for x in [item["label"], *(item.get("aliases") or [])]:
        x = re.sub(r"\s*\(.*?\)\s*$", "", x or "")
        n = norm(x)
        if len(n.strip()) >= 4 and n not in out:
            out.append(n)
    return out


def named(item: dict, d: Doc) -> bool:
    return any(n in d.n for n in names(item))


def answer(item: dict, slug: str, idx: dict) -> dict:
    """{"outcome", "method", "entry", "candidates"} for one quiz item of branch `slug`."""
    mine = subtree(slug, idx["children"])
    own = [d for s in sorted(mine) for d in idx["by_branch"].get(s, [])]
    dated = dated_kind(item["kind"])

    def find(docs):
        for d in docs:
            if item["qid"] in d.qids and (not dated or d.is_branch is False):
                return d, "qid"
        for d in docs:
            if (dated and d.is_branch) or not named(item, d):
                continue
            if not dated or date_ok(item, d):
                return d, "label"
        return None, ""

    d, how = find(own)
    if d:
        return {"outcome": "hit", "method": how, "entry": d.id, "candidates": []}
    others = [x for x in idx["by_qid"].get(item["qid"], []) if x.branch not in mine]
    d, how = find(others) if others else (None, "")
    if not d:
        d, how = find([x for x in naming(item, idx) if x.branch not in mine])
    if d:
        return {"outcome": "elsewhere", "method": how, "entry": d.id, "branch": d.branch, "candidates": []}
    lw = words(item["label"])
    scored = sorted(((jaccard(lw, x.tw), x.id) for x in own if not x.is_branch and date_ok(item, x)), reverse=True)
    if scored and scored[0][0] >= rules.PARTIAL_JACCARD:
        return {"outcome": "partial", "method": "title_date", "entry": scored[0][1], "candidates": []}
    cands = [i for j, i in scored if j >= rules.RESIDUE_JACCARD][: rules.MAX_CANDIDATES]
    if dated:
        cands += [x.id for x in own if not x.is_branch and named(item, x) and x.id not in cands][: rules.MAX_CANDIDATES - len(cands)]
    if cands:
        return {"outcome": "residue", "method": "", "entry": "", "candidates": cands}
    return {"outcome": "miss", "method": "", "entry": "", "candidates": []}


def candidates_hash(item: dict, cands: list[str], docs_by_id: dict[str, Doc]) -> str:
    """What the judge saw: the item's question and answer, and each candidate's title, date and text."""
    blob = {"item": [item["qid"], item["label"], item.get("start"), item.get("end")],
            "c": [[c, docs_by_id[c].title, docs_by_id[c].y, docs_by_id[c].text] for c in cands if c in docs_by_id]}
    return hashlib.sha256(json.dumps(blob, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ── a branch ──

def grade(items: list[dict], results: list[dict]) -> dict:
    """{"score", "letter", "items", "outcomes"}: 100 × Σ w·s / Σ w; s from the outcome, or the judgment."""
    total = sum(i["weight"] for i in items)
    got, outcomes = 0.0, defaultdict(int)
    for i, r in zip(items, results, strict=False):
        s = rules.JUDGED_SCORE[r["judged"]] if r.get("judged") else rules.OUTCOME_SCORE[r["outcome"]]
        got += i["weight"] * s
        outcomes[r["outcome"] if not r.get("judged") else f"judged_{r['judged']}"] += 1
    score = round(100 * got / total, 1) if total else None
    return {"score": score if len(items) >= rules.MIN_ITEMS else None, "raw_score": score,
            "letter": rules.letter(score, len(items)), "items": len(items), "outcomes": dict(outcomes)}


# ── the site-wide corpus ──

def map_topic(topic: dict, anchors: dict[str, list[tuple[str, float]]], idx: dict, relations: dict[str, dict]) -> dict:
    """{"status", "branches", "detail"} for one corpus topic.

    anchors: slug → [(qid, weight)] best first (non-member BranchEntity rows); relations: qid → {"P361": [...]}.
    """
    q = topic["qid"]
    main = {s: a[0][0] for s, a in anchors.items() if a}
    primary = sorted(s for s, m in main.items() if m == q or m in (topic.get("subjects") or []))
    secondary = sorted(s for s, a in anchors.items() if s not in primary and any(x == q for x, _ in a[1:]))
    if len(primary) == 1:
        return {"status": "present", "branches": primary, "detail": {"rule": "main item"}}
    if len(primary) > 1:
        return {"status": "split", "branches": primary, "detail": {"rule": "main item of several branches"}}
    # A branch named for the topic is the topic, whatever weight its mapping has (a branch "France" that maps France
    # below another item isn't France merged into "france").
    tnames = set(names({"label": topic["label"], "aliases": topic.get("aliases") or []}))
    named = sorted(d.branch for d in idx["docs"] if d.is_branch and (set(names({"label": d.title})) & tnames))  # "Germany (reunified)" is Germany
    own = [s for s in secondary if s in named]
    if own:
        return {"status": "present" if len(own) == 1 else "split", "branches": own, "detail": {"rule": "mapped by a branch named for it"}}
    parts = set(topic.get("parts") or [])
    pieces = sorted(s for s, m in main.items() if m in parts or q in (relations.get(m, {}).get("P361") or []))
    if len(pieces) >= 2:
        return {"status": "split", "branches": pieces, "detail": {"rule": "branches are its parts", "parts": [main[s] for s in pieces]}}
    if secondary:
        return {"status": "merged", "branches": secondary, "detail": {"rule": "secondary item of a branch"}}
    if len(named) == 1:
        return {"status": "present", "branches": named, "detail": {"rule": "a branch named for it, not mapped"}}
    hits = defaultdict(list)
    item = {"qid": q, "label": topic["label"], "aliases": topic.get("aliases") or [], "kind": "topic"}
    for d in idx["by_qid"].get(q, []):
        hits[d.branch].append(d.id)
    for d in naming(item, idx):
        if not d.is_branch and d.id not in hits[d.branch] and any(n in norm(d.title) for n in names(item)):
            hits[d.branch].append(d.id)
    hits = {s: v for s, v in hits.items() if v}
    best = max(hits.items(), key=lambda kv: (len(kv[1]), kv[0]), default=(None, []))
    if best[0] and len(best[1]) >= rules.MERGED_MIN_EVENTS:
        return {"status": "merged", "branches": [best[0]], "detail": {"rule": "events of one branch", "events": best[1][:10]}}
    if pieces:
        return {"status": "merged", "branches": pieces, "detail": {"rule": "one branch is its part"}}
    if hits:
        return {"status": "mentioned", "branches": sorted(hits), "detail": {"events": sorted(e for v in hits.values() for e in v)[:10]}}
    return {"status": "missing", "branches": [], "detail": {}}


def site_score(mappings: list[tuple[dict, dict]]) -> dict:
    """mappings: [(topic, mapping)] → {"score", "letter", "by_status", "major_missing"}; major topics count twice."""
    total = got = 0.0
    by = defaultdict(int)
    for t, m in mappings:
        w = 2.0 if t.get("major") else 1.0
        total += w
        got += w * rules.SITE_STATUS_SCORE[m["status"]]
        by[m["status"]] += 1
    score = round(100 * got / total, 1) if total else None
    return {"score": score, "letter": rules.letter(score, rules.MIN_ITEMS if total else 0), "by_status": dict(by),
            "topics": len(mappings), "major_missing": sum(1 for t, m in mappings if t.get("major") and m["status"] == "missing")}

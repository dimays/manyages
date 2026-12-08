"""Completeness (completeness/, ADR 0051; docs/guide/completeness.md). The jobs are `completeness_corpus`,
`completeness_quiz` and `completeness_score` (`run_jobs`); this is the owner's view and lever.

    manage.py completeness report [--branch france] [--json]      # the newest run: site score, letters, worst branches
    manage.py completeness quiz --branch france [--rebuild]        # a branch's quiz (rebuilt from Wikidata with --rebuild)
    manage.py completeness run [--branch france,japan]             # grade the live release now (= run_job completeness_score)
    manage.py completeness dryrun --snapshot content.json --branch france=Q142 [--corpus] [--out report.json]
        # no database: quizzes from Wikidata for the named branches, graded on a snapshot file; with --corpus the
        # site-wide mapping too, each branch's main item taken from its first Wikipedia citation
"""

import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from completeness import rules, score


def _fetcher(offline_policy: bool):
    from ingest.http import Fetcher

    if not offline_policy:
        return Fetcher()
    from evidence.publishers import defaults_for

    # No database: the publishers' defaults from the code decide (Wikidata and Wikipedia are `allowed`).
    return Fetcher(publisher_policy=lambda d: defaults_for(d).get("fetch_policy", "allowed"))


def resolve_offline(fetcher, titles: list[str], cache: Path | None) -> dict[str, str]:
    """{title: qid} through the MediaWiki API, 50 a request, with a JSON file as the cache (no WikiTitle rows)."""
    from ingest import wikidata

    have = json.loads(cache.read_text()) if cache and cache.exists() else {}
    todo = sorted(t for t in titles if t not in have)
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        data = wikidata.api_get(fetcher, {"action": "query", "prop": "pageprops", "ppprop": "wikibase_item", "redirects": "1", "titles": "|".join(batch)})
        q = data.get("query", {})
        norm = {n["from"]: n["to"] for n in q.get("normalized", [])}
        redir = {r["from"]: r["to"] for r in q.get("redirects", [])}
        pages = {p["title"]: p for p in q.get("pages", [])}
        for t in batch:
            target = redir.get(norm.get(t, t), norm.get(t, t))
            have[t] = (pages.get(target, {}).get("pageprops") or {}).get("wikibase_item", "")
        if cache:
            cache.write_text(json.dumps(have))
    return {t: q for t, q in have.items() if q}


class Command(BaseCommand):
    help = "Completeness: quizzes, grades and the site-wide corpus (ADR 0051)."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        p = sub.add_parser("report")
        p.add_argument("--branch")
        p.add_argument("--top", type=int, default=25)
        p.add_argument("--json", action="store_true")
        p = sub.add_parser("quiz")
        p.add_argument("--branch", required=True)
        p.add_argument("--rebuild", action="store_true")
        p = sub.add_parser("run")
        p.add_argument("--branch", help="Comma-separated slugs: only these (no corpus mapping).")
        p = sub.add_parser("dryrun")
        p.add_argument("--snapshot", required=True)
        p.add_argument("--branch", action="append", default=[], help="slug=QID (repeatable): the branch's main Wikidata item.")
        p.add_argument("--corpus", action="store_true", help="Also build the corpus and map it (about 40 Wikidata requests).")
        p.add_argument("--titles-cache", default="var/completeness-titles.json")
        p.add_argument("--out")

    def handle(self, *args, action, **o):
        getattr(self, f"do_{action}")(**o)

    # ── database ──

    def do_report(self, branch=None, top=25, json_=False, **o):
        from completeness.models import BranchGrade, EvalRun, ItemResult

        run = EvalRun.objects.filter(finished_at__isnull=False).order_by("-started_at").first()
        if run is None:
            raise CommandError("no completed run yet: manage.py completeness run")
        w = self.stdout.write
        if branch:
            g = BranchGrade.objects.filter(branch__slug=branch).order_by("-run__started_at").first()
            if g is None:
                raise CommandError(f"{branch}: not graded")
            w(f"{branch}: {g.letter} {g.score} ({g.items} items) run {g.run_id} on {g.run.release_version}")
            for r in ItemResult.objects.filter(run=g.run, item__branch__slug=branch).select_related("item").order_by("outcome", "-item__weight"):
                w(f"  {r.outcome:9} {r.item.kind:7} {r.item.label} ({r.item.qid}) {r.entry or ''} {r.candidates or ''}")
            return
        s = run.summary
        if o.get("json"):
            w(json.dumps(s, indent=1))
            return
        site = s.get("site") or {}
        w(f"run {run.pk} ({run.scope}) on release {run.release_version}, {run.started_at:%Y-%m-%d %H:%M}")
        w(f"site: {site.get('letter', '—')} {site.get('score')}  {site.get('by_status')}  major missing: {site.get('major_missing')}")
        w(f"branches: {s.get('letters')}  graded {s.get('graded')}  unquizzed {s.get('unquizzed')}")
        for g in BranchGrade.objects.filter(run=run, score__isnull=False).select_related("branch").order_by("score")[:top]:
            w(f"  {g.letter} {g.score:5.1f} {g.branch.slug} {g.outcomes}")

    def do_quiz(self, branch, rebuild=False, **o):
        from django.utils import timezone

        from completeness import quiz
        from completeness.models import QuizItem
        from timeline.models import Branch

        b = Branch.objects.filter(slug=branch).first()
        if b is None:
            raise CommandError(f"no branch {branch}")
        if rebuild:
            from completeness import stages

            with _fetcher(False) as f:
                self.stdout.write(json.dumps(stages.rebuild_now(f, b, today=timezone.localdate(), log=self.stdout.write)))
        for i in QuizItem.objects.filter(branch=b).order_by("kind", "-weight"):
            self.stdout.write(f"{i.kind:7} {i.weight:4.2f} {i.qid:10} {i.label} — {i.question}")

    def do_run(self, branch=None, **o):
        from completeness import runner

        with _fetcher(False) as f:
            r = runner.run(fetcher=f, branches=branch.split(",") if branch else None)
        if r is None:
            raise CommandError("no live release to grade")
        self.stdout.write(json.dumps(r.summary, indent=1))

    # ── no database ──

    def do_dryrun(self, snapshot, branch, corpus=False, titles_cache=None, out=None, **o):
        from completeness import corpus as corpus_mod
        from completeness import quiz
        from governance.metrics import now_year
        content = json.loads(Path(snapshot).read_text())
        bs = {b["id"]: b for b in content["branches"]}
        samples = dict(x.split("=", 1) for x in branch)
        unknown = sorted(set(samples) - set(bs))
        if unknown:
            raise CommandError(f"not in the snapshot: {', '.join(unknown)}")
        w = self.stdout.write
        report = {"snapshot": snapshot, "branches": {}, "site": None}
        with _fetcher(True) as f:
            w(f"User-Agent: {f.user_agent}")
            qmap = resolve_offline(f, sorted(score.titles_in(content)), Path(titles_cache) if titles_cache else None)
            idx = score.index(content, qmap)
            today = date.today()
            for slug, qid in samples.items():
                b = bs[slug]
                start, end = b["start"], b.get("end") if b.get("end") is not None else now_year(today)
                errors = []
                chosen = quiz.build_for(f, [qid], start, end, errors=errors)
                for e in errors:
                    w(f"  {slug}: {e[:160]}")
                items = [{"qid": c.qid, "label": c.label, "aliases": [], "kind": c.kind, "start": c.start, "end": c.end,
                          "weight": rules.weight(c.kind, c.sitelinks), "question": quiz.question(c, b["name"]), "enwiki": c.enwiki}
                         for c in chosen]
                answers = [score.answer(i, slug, idx) for i in items]
                g = score.grade(items, answers)
                report["branches"][slug] = {**g, "anchor": qid, "results": [{**i, **a} for i, a in zip(items, answers)]}
                w(f"{slug:16} {g['letter']} {g['raw_score']}  {g['items']} items  {g['outcomes']}")
            if corpus:
                cache = Path(titles_cache) if titles_cache else None
                topics = corpus_mod.collect(f, resolve=lambda titles: resolve_offline(f, titles, cache))
                # Each branch's main item: its first Wikipedia citation's QID (no BranchEntity rows without a database).
                anchors = defaultdict(list)
                for b in content["branches"]:
                    for c in b.get("cites") or []:
                        q = qmap.get(score.wiki_title(c.get("u", "")))
                        if q and q not in [a for a, _ in anchors[b["id"]]]:
                            anchors[b["id"]].append((q, 1.0))
                rel = {}
                pairs = []
                for t in topics:
                    td = {"qid": t.qid, "label": t.label, "aliases": [], "parts": t.parts, "subjects": t.subjects, "major": t.major}
                    pairs.append((td, score.map_topic(td, dict(anchors), idx, rel)))
                site = score.site_score(pairs)
                by_group = defaultdict(Counter)
                for t, (td, m) in zip(topics, pairs):
                    by_group[t.group][m["status"]] += 1
                missing = [{"qid": td["qid"], "label": td["label"]} for td, m in pairs if td["major"] and m["status"] == "missing"][:40]
                split = [{"label": td["label"], "branches": m["branches"]} for td, m in pairs if m["status"] == "split"][:20]
                merged = [{"label": td["label"], "branches": m["branches"], "rule": m["detail"].get("rule")} for td, m in pairs if m["status"] == "merged"][:20]
                report["site"] = {**site, "by_group": {k: dict(v) for k, v in by_group.items()}, "major_missing_sample": missing,
                                  "split_sample": split, "merged_sample": merged}
                w(f"site: {site['letter']} {site['score']}  {site['by_status']}  ({site['topics']} topics, {site['major_missing']} major missing)")
        if out:
            Path(out).write_text(json.dumps(report, indent=1, ensure_ascii=False))
            w(f"wrote {out}")

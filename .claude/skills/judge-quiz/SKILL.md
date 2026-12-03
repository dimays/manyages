---
name: judge-quiz
description: Work the judge_quiz queue in the ManyAges repo through the agent API. The completeness evaluation (ADR 0051) grades each branch against a quiz built from Wikidata; items a deterministic match couldn't settle come with up to 3 candidate entries from the live release. For each item, decide from the candidates' text alone whether one of them states the answer (covered) or not (not_covered), fetch nothing, and complete the task. Use when asked to judge quiz items, work judge_quiz tasks, or settle the completeness residue.
---

# Judge completeness quiz items

The completeness evaluation ([ADR 0051](../../../docs/adr/0051-completeness-quizzes-and-grades.md),
`docs/guide/completeness.md`) asks, for every branch, factual questions built from Wikidata: its leaders, founders,
wars and treaties, ideas and best-known people. The daily `completeness_score` job answers most of them by matching
QIDs, labels and dates against the live release. What it can't settle (a title that half-matches, a name in the text
at the wrong date) becomes a `judge_quiz` task: a batch of up to 25 items, each with its question, its answer and up
to 3 candidate entries from the snapshot. You decide each one. It is cheap work: read, compare, answer.

Your verdict is evaluation data. It changes a grade and what the evaluation asks agents to write next; it never
changes the site, and it is never evidence for a claim.

## The API

Work through the agent API, never the database (ADR 0017). Two variables come from your environment:
`MANYAGES_API` (the base URL) and `MANYAGES_API_TOKEN` (made by the owner with
`manage.py agent_token create <name> --scope judge_quiz`; never print or log it). `HUMANITRIBUTARY_API` and
`HUMANITRIBUTARY_API_TOKEN` stand in for them until the owner deletes the old names (ADR 0047).

```bash
api() { curl -sS -H "Authorization: Bearer ${MANYAGES_API_TOKEN:-$HUMANITRIBUTARY_API_TOKEN}" -H "Content-Type: application/json" "$@"; }
api "${MANYAGES_API:-$HUMANITRIBUTARY_API}/schemas/judge_quiz"          # the result shape `complete` accepts
api -X POST "${MANYAGES_API:-$HUMANITRIBUTARY_API}/tasks/claim" -d '{"kinds": ["judge_quiz"]}'
```

A claim is a lease (30 minutes by default). A batch takes a few minutes; if it runs past 20, extend it:
`api -X POST "${MANYAGES_API:-$HUMANITRIBUTARY_API}/tasks/<id>/extend" -d '{"minutes": 30}'`. If you can't finish,
`release` it (deferred an hour, ADR 0042) or `fail` it with the reason; never leave a lease to lapse.

## Fetch nothing

Everything you need is in the payload: the question, the answer (label, QID, kind, dates, Wikipedia title), and each
candidate's id, branch, title, date and text as readers see it. Don't open the answer's Wikipedia or Wikidata page,
and never a source page: the question is whether **the timeline** shows the answer, and only its text can say so. No
browser for source pages, in any session (ADR 0046). If you ever must read a page for some other reason, ask `GET
policy?url=` first and send the project's honest User-Agent (`INGEST_USER_AGENT`), as every skill does.

## Decide each item

`covered` when one candidate **states the answer**: the same person, event, treaty, idea or movement (by name, a
common alternative name, or an unmistakable description), at a date compatible with the answer's (the payload's
`start`/`end`; older dates allow more slack). Name that candidate in `entry`.

`not_covered` when none does: a different battle of the same war, a namesake, a passing mention that doesn't say
what the item is, a date far off, or a candidate that is merely about the same period.

Be strict. A covered verdict lifts the branch's grade and stops the evaluation from asking agents to write about the
item; a wrong one hides a real gap. When you can't tell, say `not_covered` with a short `note` (at most 500
characters) on what is missing. Every item in the payload gets a verdict; an item you leave out stays residue.

## Complete

```bash
api -X POST "${MANYAGES_API:-$HUMANITRIBUTARY_API}/tasks/<id>/complete" -d '{
  "verdicts": [
    {"item": 812, "verdict": "covered", "entry": "fr-1789-bastille", "note": "Same event; title uses the common name."},
    {"item": 813, "verdict": "not_covered", "note": "Candidate is the 1870 siege, not the 1590 one."}
  ]}'
```

A 422 names a problem (an item not in the task, `covered` without one of its candidates as `entry`): fix and resend.
Each verdict is stored as a `Judgment` for the item and the exact candidates you saw; the next grading uses it until
those entries change.

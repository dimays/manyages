# 0052 — The agents read only the MANYAGES_* variables; the fallback to the old names is removed

**Status:** accepted (December 2026; the owner deleted the old variables, and rounds have run on the new names since December 4); amends [0047](0047-manyages-variable-names.md) (its second step is done: the fallback is gone)

## Context

ADR 0047 renamed the agent environment variables to `MANYAGES_API`, `MANYAGES_API_TOKEN`, `MANYAGES_TOKEN_<ROLE>`
and `MANYAGES_AGENT`, and had every reader fall back to the old `HUMANITRIBUTARY_*` name while environments moved.
It planned two steps (the manual's procedure 20): once a round had worked on the new names, the owner deletes the
old variables; then a follow-up removes the fallback. Rounds in the `manyages-work` cloud environment have run on the
new names since December 4, 2026, and the owner has deleted the old variables there. The fallback now only makes
every snippet longer and lets a stale old variable on someone's laptop answer for a blank new one.

## Decision

**Every reader takes the new name only.**

- The task skills' `api()` sends `$MANYAGES_API_TOKEN` (the `judge-quiz` skill, `${MANYAGES_TOKEN_JUDGE:-$MANYAGES_API_TOKEN}`),
  and every URL is `"$MANYAGES_API/…"`.
- `run-round` has no `tokvar` helper: `api <ROLE>` reads `MANYAGES_TOKEN_<ROLE>` by the variable's name
  (`${!tok:-}`), refuses an empty or unset one with "no token for <ROLE>" before `curl` runs, and never prints the
  value. A role agent puts its token in place with `export MANYAGES_API_TOKEN="$MANYAGES_TOKEN_WRITER"`.
- `work/management/commands/tasks.py` reads `MANYAGES_AGENT` directly; the `_env` helper is gone.
- `tests/test_agent_env.py` (no database) checks that each helper uses the new names, ignores an old variable left
  in the environment, and that no skill names a `HUMANITRIBUTARY_*` variable.
- Procedure 20 is kept as a record and marked done; there is nothing left in it to do.

ADR 0047's text stays as it was: it records the transition. The other identifiers ADR 0043 kept (the Django
project, the database and MinIO users, the S3 buckets, the Heroku app `humanitributary-staging` and its pipeline,
the local paths) are unchanged.

## Consequences

- An environment that still has only an old `HUMANITRIBUTARY_*` variable stops working: a task skill's call has no
  URL or no token (an error under `set -u`, else a 401), and `run-round` reports the role's token as missing and
  leaves the role out (or stops, for the round and reviewer tokens). The fix is to set the new name (procedure 15
  or 09).
- A blank new variable no longer lets a stale old token through.
- The snippets are shorter, and the docs name one set of variables.

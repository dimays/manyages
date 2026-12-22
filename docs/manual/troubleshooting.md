# Troubleshooting

Purpose: This file gives the usual symptoms, their causes, and the actions that correct them.

Find the symptom in the first column. Do the action in the third column. If the action names a procedure, do the
procedure.

## Jobs and the worker

| Symptom | Cause | Action |
|---|---|---|
| A job fails at each run. The console shows its row in red, and an alert came. | The source is down, the source changed its format, or the code has a fault. | Read the error of the newest run. Do procedure [05](procedures/05-run-a-failed-job-again.md). If it fails again, pause the job with procedure [06](procedures/06-pause-and-resume-a-job.md). |
| The error says `interrupted (the runner exited before finishing)`. | The process stopped in the run: a deploy, a restart or a config change. | No action. The job runs again at its next due time. |
| The same job shows `interrupted` again and again, with no deploy near those times. | The worker used too much memory, and Heroku stopped it. | Look for `Error R14` or `Error R15` in `heroku logs --dyno worker`. If you find them, tell the developer the name of the job. Do not run the job again and again. |
| The error says that a publisher is `browser_only`, names `NEVER_FETCH`, or says that `robots.txt` disallows the path. | The source policy refused the request. The policy is correct. The feed or the URL is not. | Clear `enabled` on the `Feed` row in the admin, and give a `disabled_reason`. |
| The error says `answered with a bot challenge`. | The host showed a CAPTCHA. The Fetcher stops all requests to that host for the rest of the run. | No action for one run. `link_health` skips the host for 14 days (`BLOCKED_COOLDOWN_DAYS`). If it occurs at each run, stop the feed. |
| The runs of one source show many 429 or 503 answers. | The source limits the rate of requests. The Fetcher waits and tries again, with the `Retry-After` time. | If the source states a rate, add the host to `HOST_DELAY` in `ingest/policy.py`. Increase the interval of the `Feed` row. |
| The error is a Python exception in a parser. | The source changed the format of its pages. | Correct the parser. Record the test cassette again with `tests/record_fixtures.py`. Deploy with procedure [11](procedures/11-deploy-a-code-change.md). |
| The Dashboard of the console says that no worker runs, or no job ran for 30 minutes. | The `worker` dyno is not up, or it is at 0. | Run `heroku ps -a humanitributary-staging`. If no worker shows, run `heroku ps:scale worker=1 -a humanitributary-staging`. Read `heroku logs --tail -a humanitributary-staging`. |
| The card of a run shows a runtime in amber, for example `2.1× usual`. | The run took at least 1.5 times the median runtime of the job, and more than its p90. A source is slow, the job had more items, or the database was busy. | Open the run. Read the times of the requests in its log. If each run of the job is slow, examine the source or the size of the batch. |
| The card of a run shows a long gray `Wait after due` or `Queued` segment. | The worker ran other jobs first, or no worker ran. | Examine the run graph for long runs before it. If no worker runs, do the action for "no worker runs" in this table. |
| The card of a run says `Wait: not recorded`. | The run is older than the record of due times, or it is the first run of the job. | No action. New runs record the time. |
| A console action stays `pending`. | No worker holds the scheduler lock, or the worker is in a long job. | If the action page says that no worker runs, start the worker. Otherwise wait for the job to end. You can withdraw a `pending` action from its page. |
| `run_job` prints `another run_jobs holds the lock; exiting`. | The worker runs a job now. Only one runner can hold the lock. | Wait some minutes and do the command again. Or use the console action, which runs between jobs. |
| `run_jobs --list` shows a job as paused. | An operator paused it from the console. | Read who paused it and why on the page of the job in the console. Resume it with procedure [06](procedures/06-pause-and-resume-a-job.md). |
| A job is not on the Jobs page or in `/healthz`. | An operator archived it. | Open the page "Archived jobs" of the console. Read who archived it and why. To bring it back, do procedure [17](procedures/17-archive-and-unarchive-a-job.md). |
| A run shows as "Cancelled" on the Runs page, with an error that starts with `stopped:`. | An operator archived its job while it ran. The run stopped at its next request. | No action. The stop is not a failure. |
| The Dashboard shows a job with an amber "Paused" badge, and its last runs failed. | An operator paused the job after the failures. A paused job is not a problem. | No action. When you correct the cause, resume the job with procedure [06](procedures/06-pause-and-resume-a-job.md). |

## The queue and the agents

| Symptom | Cause | Action |
|---|---|---|
| The queue of `write_event` tasks is empty. | The daily cap is full, no story is at the threshold, an operator paused `process`, or the worker is not up. | Examine the card of the kind on the Work page of the console. If the cap holds stories (`tasks_held_by_daily_cap`), wait for the next day or do procedure [08](procedures/08-change-a-cap-or-a-threshold.md). |
| The queue of `fill_gap` tasks is empty. | The daily cap `FILL_GAP_TASKS_PER_DAY` is full, or each branch has its maximum of open tasks. A task that waits for a person does not count as open. | Examine the wave card on the Work page of the console. It shows the gaps that waited for the daily cap. Complete the open tasks first. Do procedure [19](procedures/19-review-the-items-that-need-a-person.md) for the tasks that wait for a person. |
| An agent gets `{"task": null}`. | No queued task has a kind in the scopes of the agent. | Examine the queue for each kind on the console. Give the agent a token for a kind that has tasks. |
| An agent gets 401. | The session has no token, or the token is unknown or revoked. | Make sure that the session has `MANYAGES_API_TOKEN`. The system does not read the old `HUMANITRIBUTARY_*` names. Do procedure [09](procedures/09-replace-an-agent-token.md). |
| An agent gets 403. | The token does not have the scope of that task kind. | Make a token with that scope with procedure [09](procedures/09-replace-an-agent-token.md). |
| An agent gets 409 on `complete`. | The agent does not hold the task now. Another agent took it after the lease time. | Tell the agent to claim a new task. |
| An agent gets 422 on `complete`. | The result does not match the schema of its kind, or the API cannot apply it. | Read the list of problems in the answer. The agent still holds the task. Correct the result and send it again. |
| An agent gets 422 on `complete` or `edits/check`, and the problem says "the closest passage is". | The excerpt is not on the stored copy of the page. Only spaces and line breaks can be different (ADR 0036). | Tell the agent to copy the excerpt from the stored text (`GET documents/<id>`) or from the closest passage. The agent still holds the task. |
| An agent gets 403 on `GET documents/<id>`. | The agent does not hold a task with that page in its evidence pack. | Tell the agent to claim the task first. A reviewer uses a token with the scope `review`, and an entry in review must cite the page. |
| The "evidence ready" share on the Work page is low. | The tasks cite only Wikipedia, unrated publishers, `browser_only` sites or sites that refuse scripts. Or `prefetch_sources` did not run. | Do procedure [16](procedures/16-measure-the-evidence-coverage.md). Make sure that `prefetch_sources` has runs with the status `ok` or `partial`. |
| An agent gets 429 from the agent API. | The token made more than `AGENT_API_RATE_PER_MINUTE` (120) requests in one minute. | Wait the number of seconds in `retry_after`, then continue. |
| A task shows "Deferred" and "needs browser" on the console. | An agent needed a page that only a person can read, and it released the task (ADR 0042). | For a `verify_claim`, `fill_gap` or `write_event` task, do procedure [19](procedures/19-review-the-items-that-need-a-person.md). For a different kind, do procedure [18](procedures/18-do-a-task-that-needs-a-browser.md). |
| The Review badge in the sidebar shows a number. | Items wait for your read of a `browser_only` page (ADR 0046), or pictures for events wait for your decision (ADR 0048). No agent does them. | For a claim, a draft or a task, do procedure [19](procedures/19-review-the-items-that-need-a-person.md). For an image or an image flag, do procedure [21](procedures/21-review-event-images.md). |
| A task shows "Deferred" with a time "not before", and no need. | An agent released the task. Agents do not get it until that time. | Wait. If the task must run now, requeue it on the console. |
| `GET policy` says `may_fetch: false` for a site that agents need. | The site is `browser_only`, `citation_only` or unrated, or it blocks AI crawlers. | If the site has no tier, read its terms. Then give it a tier and a policy with procedure [12](procedures/12-add-a-data-source.md). The Work page lists the unrated sites that agents asked about. |
| `POST complete` gives a 422 with `fields`. | A value in the result is too long for its column. The task is still with the agent. | The agent corrects the value and sends the result again. If `fields` names `entry.sort_key`, tell the developer. |
| `POST complete` gives a 422 that names an `excerpt`. | The excerpt has more than 25 words. The task is still with the agent. | The agent copies a shorter passage from the page and sends the result again. |
| `POST complete` gives a 500 with `exception`. | An unexpected error in the API. The API keeps nothing from the request. | Read the web log for the traceback (logger `agentapi`). The agent sends the request again later, or releases the task with a reason. |
| A task shows as stuck on the console. | The lease time is past, and the agent did not release the task. | Do procedure [07](procedures/07-release-a-stuck-task.md). |
| A task failed with `lease expired after 3 attempts`. | Three agents claimed the task and none completed it. | Read the payload and the error of the task. If the task is valid, requeue it on the console. |
| `agent_token create` says that a token with that name exists. | Each name can have only one token, also after a revoke. | Choose a new name. See procedure [09](procedures/09-replace-an-agent-token.md). |

## Publish and the page

| Symptom | Cause | Action |
|---|---|---|
| `publish` says `Unchanged since <version> (content and page)`. | No published entry and no page input changed since the newest release. The drafts can still have the status `review`. | Make sure that you applied the edit file and that its `approve` operations ran. Find the drafts in the admin with the status `review`. |
| `publish` says `publish refused:` and names the gates. | A release gate failed. The command wrote nothing. | See the gate table in procedure [03](procedures/03-publish-a-release.md). |
| The page did not change after a deploy. | The page at `/` comes from the latest release, not from the deployed code. | If the change is in a page input, such as `site/template.html`, publish with procedure [03](procedures/03-publish-a-release.md). |
| The page did not change after a publish. | The `web` dyno reads the pointer at most once a minute. A browser can keep the page for 5 minutes. | Run `curl -sI https://manyages.com/` and read `X-Release`. If it names the new version, load the page again after 5 minutes. |
| `/` answers 503 with `Nothing is published yet.` | The `releases` bucket has no pointer. | Publish a release with procedure [03](procedures/03-publish-a-release.md). |
| An entry page, such as `/e/<slug>`, answers 503 with `The entries can't be read just now`. | The `web` dyno cannot read `content.json` of the release from the `releases` bucket. The page at `/` can still work. | Run `curl -s https://data.manyages.com/healthz` and read the result for the stores. The dyno tries again after 1 minute. |
| `/healthz` answers 503. | The database or one of the two stores does not answer. | Read the JSON of `/healthz`. Run `heroku pg:info -a humanitributary-staging`. Make sure that the app has the S3 config vars. |
| `apply_edits` says `nothing applied` and lists problems. | One or more operations are not valid. The command keeps nothing. | Send the problems to the reviewer. Apply the corrected file with procedure [02](procedures/02-review-drafts-and-apply-an-edit-file.md). |

## CI and deploys

| Symptom | Cause | Action |
|---|---|---|
| CI fails on `check-guide`. | The change touches code that a guide chapter covers, and the chapter has no new stamp. | Run `make check-guide`. Read the diff that it names. Update the chapter. Run `make guide-stamp CHAPTER=<chapter>`, and commit `docs/guide/stamps.json`. |
| CI fails on `check-adr`. | An ADR has a bad name, title or Status line, or the index is old. | Run `make check-adr` and read the problems. Run `make adr-index` to write the index again. |
| CI fails on `check-manual`. | A sentence in `docs/manual/` breaks an STE rule. | Run `make check-manual`. Write the sentence again with the rules in [the manual's README](README.md#the-rules-of-the-text). |
| CI fails in the tests or the release gates. | The change has a fault, or the content in the archive fails a gate. | Run `make check-pr` on your computer. Read the output of the lane that failed. |
| A deploy fails in the release phase. | A migration failed. Heroku keeps the earlier release live. | Run `heroku releases:output -a humanitributary-staging`. Correct the migration with procedure [11](procedures/11-deploy-a-code-change.md). |
| Heroku did not deploy after a merge. | CI did not pass on `main`, or the automatic deploy is off. | Examine the checks of the newest commit on `main`. Examine the Deploy tab of the app on the Heroku dashboard. |

## The daily round

| Symptom | Cause | Action |
|---|---|---|
| No round shows on the Work page after the scheduled time. | An operator paused the rounds, the routine did not start, or the environment has no token for a role. | Look for the badge Paused. Open the run of the scheduled task at `https://claude.ai/code/routines` and read its log. If a token is not there, do procedure [15](procedures/15-set-up-the-daily-round.md) again. |
| A round shows "Held for review". | A release gate failed, or the review needs the owner. | Open the page of the round and read its notes. Correct the cause, then do procedure [01](procedures/01-run-a-round-by-hand.md). |
| A round shows the state `failed`, with "interrupted" in its history. | The session stopped before the end. After 12 hours, the next start closes such a round. | Release each stuck task with procedure [07](procedures/07-release-a-stuck-task.md). The next round continues the work. |
| The API answers `busy` to the routine. | Another round is still open. | Wait for it to finish. If it is older than 12 hours, the next start closes it. |
| A complete call answers 409 with `"retryable": true`. | Two agents wrote at the same time, and Postgres found a conflict at the commit. Nothing changed. | No action. The agent sends the same request again. |


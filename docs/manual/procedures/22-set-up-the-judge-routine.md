# 22. Set up the judge routine

Purpose: This procedure tells how to make the token of the judge and the routine that does the `judge_quiz` tasks
each day.

The completeness evaluation grades each branch against a quiz (ADR 0051). The job `completeness_score` cannot
decide some items. It puts them in `judge_quiz` tasks, at most 2 each day. The judge routine does these tasks. It is
not part of the daily round. It has its own token and its own schedule.

Do this procedure one time.

## Before you start

- You did procedure [15](15-set-up-the-daily-round.md), and the cloud environment `manyages-work` exists.
- You have the Heroku CLI, and it has access to the app `humanitributary-staging`.
- You have a password manager for the token.

## Procedure

1. Make the token of the judge, and copy the token into your password manager:

   ```bash
   heroku run -a humanitributary-staging -- python manage.py agent_token create quiz-judge --scope judge_quiz --by human:<your user name>
   ```

   Make sure that the token has only the scope `judge_quiz`.
2. Open `https://claude.ai/code` and open the cloud environment `manyages-work`.
   Make sure that it is the environment of the daily round.
3. Add one environment variable, on a new line:

   ```text
   MANYAGES_TOKEN_JUDGE=<the token of quiz-judge>
   ```

   Make sure that the other variables do not change.
4. Open `https://claude.ai/code/routines` and make a new scheduled task. Use the values of the table below.
   Make sure that the task uses the environment `manyages-work`.
5. Set the schedule to the custom cron `30 9 * * *`.
   Make sure that the page shows the time 09:30 UTC each day.
6. Remove the connectors that the task does not need.
   Make sure that the task has no connector.
7. Save the task. Then click "Run now".
   Make sure that a session starts.
8. Read the summary at the end of the session.
   Make sure that it gives the number of tasks and verdicts, or the text "No judge_quiz task waits".

| Field | Value |
|---|---|
| Name | `Daily quiz judge` |
| Repository | `dimays/manyages`, the default branch `main` |
| Cloud environment | `manyages-work` |
| Schedule | the cron `30 9 * * *` (UTC) |
| Prompt | `Judge today's completeness quiz items. Follow the section "The daily routine" of .claude/skills/judge-quiz/SKILL.md exactly. Do not change, commit or push files in the repository.` |

> **NOTE:** The routine starts after the daily round (06:00 UTC), so the two do not use the plan at the same time.
> The job `completeness_score` runs each day. The routine does the tasks of the last run.

> **CAUTION:** Do not put the token in the prompt, in the repository or in a URL. The routine reads the token from
> the environment only.

> **NOTE:** To stop the judge, pause or delete the scheduled task at `https://claude.ai/code/routines`. Each item
> without a verdict counts as not covered.

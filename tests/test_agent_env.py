"""The agent environment variables' names (ADR 0047; the old names' fallback removed by ADR 0052). No database.

Each skill's API helper is copied out of its SKILL.md and run in bash, in a subprocess whose environment holds only
fake values, with a stand-in `curl` on PATH that prints its arguments. Only the `MANYAGES_*` names are read: an old
`HUMANITRIBUTARY_*` variable left in an environment is ignored, and run-round never prints a token's value.
"""

import os
import re
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management.base import CommandError
from django.test import SimpleTestCase

SKILLS = settings.BASE_DIR / ".claude" / "skills"
ROLE_SKILLS = ("drain-write-events", "fill-gaps", "map-branch-entities", "review-branch-proposals", "verify-claims")
ALL_SKILLS = ROLE_SKILLS + ("verify-stale-claims", "judge-quiz", "run-round")
URL = "$MANYAGES_API"

# Fake values only: never a real token in a test.
NEW_URL, OLD_URL = "https://new.invalid/api/agent", "https://old.invalid/api/agent"
NEW_TOKEN, OLD_TOKEN = "fake-new-token", "fake-old-token"


def _text(skill: str) -> str:
    return (SKILLS / skill / "SKILL.md").read_text()


def _role_helper(skill: str) -> str:
    match = re.search(r"^api\(\) \{.*\}$", _text(skill), re.M)
    assert match, f"{skill}: no api() helper"
    return match.group(0)


def _round_helpers() -> str:
    match = re.search(r"^api\(\) \{.*?\"\$@\"; \}$", _text("run-round"), re.M | re.S)
    assert match, "run-round: no api() helper"
    return match.group(0)


class AgentEnvTests(SimpleTestCase):
    def setUp(self):
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        curl = Path(self.bin.name) / "curl"
        curl.write_text('#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done\n')
        curl.chmod(0o755)

    def _bash(self, script: str, **env) -> subprocess.CompletedProcess:
        environ = {"PATH": f"{self.bin.name}:/usr/bin:/bin", **env}
        return subprocess.run(["bash", "-c", "set -euo pipefail\n" + script], env=environ, capture_output=True, text=True, timeout=30)

    def _call(self, helper: str, call: str, **env) -> list[str]:
        result = self._bash(f"{helper}\n{call}", **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_every_role_skill_reads_only_the_new_names(self):
        call = f'api "{URL}/probe"'
        for skill in ROLE_SKILLS + ("judge-quiz",):
            helper = _role_helper(skill)
            with self.subTest(skill=skill, names="both"):
                out = self._call(helper, call, MANYAGES_API=NEW_URL, MANYAGES_API_TOKEN=NEW_TOKEN,
                                 HUMANITRIBUTARY_API=OLD_URL, HUMANITRIBUTARY_API_TOKEN=OLD_TOKEN)
                self.assertIn(f"Authorization: Bearer {NEW_TOKEN}", out)
                self.assertIn(f"{NEW_URL}/probe", out)
            with self.subTest(skill=skill, names="old only"):
                # The old names are ignored: under set -u an unset MANYAGES_* stops the call before curl.
                result = self._bash(f"{helper}\n{call}", HUMANITRIBUTARY_API=OLD_URL, HUMANITRIBUTARY_API_TOKEN=OLD_TOKEN)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(OLD_TOKEN, result.stdout)
                self.assertNotIn(OLD_URL, result.stdout)

    def test_judge_quiz_prefers_its_own_token(self):
        helper = _role_helper("judge-quiz")
        out = self._call(helper, f'api "{URL}/probe"', MANYAGES_API=NEW_URL, MANYAGES_TOKEN_JUDGE="fake-judge-token",
                         MANYAGES_API_TOKEN=NEW_TOKEN, HUMANITRIBUTARY_API_TOKEN=OLD_TOKEN)
        self.assertIn("Authorization: Bearer fake-judge-token", out)

    def test_run_round_reads_each_role_by_its_new_name_without_printing_a_value(self):
        helpers = _round_helpers()
        call = f'api ROUND "{URL}/probe"'
        out = self._call(helpers, call, MANYAGES_API=NEW_URL, MANYAGES_TOKEN_ROUND=NEW_TOKEN,
                         HUMANITRIBUTARY_API=OLD_URL, HUMANITRIBUTARY_TOKEN_ROUND=OLD_TOKEN)
        self.assertIn(f"Authorization: Bearer {NEW_TOKEN}", out)
        self.assertIn(f"{NEW_URL}/probe", out)

        # A missing or empty token is an error, not an empty header, and curl is never called; an old name is ignored.
        for env in ({}, {"MANYAGES_TOKEN_ROUND": ""}, {"HUMANITRIBUTARY_TOKEN_ROUND": OLD_TOKEN}):
            with self.subTest(env=sorted(env)):
                result = self._bash(f"{helpers}\n{call}", MANYAGES_API=NEW_URL, **env)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Authorization", result.stdout)
                self.assertIn("no token for ROUND", result.stderr)

        # A role agent's token is put in place by name, never echoed.
        brief = re.search(r"`(export MANYAGES_API_TOKEN=\"\$MANYAGES_TOKEN_WRITER\")`", _text("run-round"))
        self.assertTrue(brief, "run-round briefs role agents with the variable's name")
        result = self._bash(f'{brief.group(1)}\nprintf "%s" "${{#MANYAGES_API_TOKEN}}"', MANYAGES_TOKEN_WRITER=NEW_TOKEN)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, str(len(NEW_TOKEN)))

    def test_no_skill_names_an_old_variable(self):
        for skill in ALL_SKILLS:
            with self.subTest(skill=skill):
                self.assertNotIn("HUMANITRIBUTARY_", _text(skill))
                self.assertNotIn("tokvar", _text(skill))

    def test_tasks_reads_only_the_new_agent_name(self):
        from work.management.commands.tasks import _agent

        with mock.patch.dict(os.environ, {"MANYAGES_AGENT": "agent:new", "HUMANITRIBUTARY_AGENT": "agent:old"}):
            self.assertEqual(_agent(""), "agent:new")
        with mock.patch.dict(os.environ, {"HUMANITRIBUTARY_AGENT": "agent:old"}):
            os.environ.pop("MANYAGES_AGENT", None)
            with self.assertRaises(CommandError):
                _agent("")

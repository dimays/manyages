"""The reader's ways into the page (site/template.html, the "// <reader>" section), run in Node by site/test-reader.mjs:
"On this day" (the days a date text names, BCE dates, ranges, "c." days and asides left out), the starting points picked
from the content, "Surprise me", how selections become browser history (Back and Forward walk the entries opened; a held
arrow key is one entry), and the links an entry is shared by."""

import shutil
import subprocess
from unittest import TestCase, skipUnless

from django.conf import settings


class ReaderLogic(TestCase):
    @skipUnless(shutil.which("node"), "needs Node")
    def test_reader_logic(self):
        r = subprocess.run(["node", str(settings.SITE_DIR / "test-reader.mjs")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue(r.stdout.startswith("ok "), r.stdout)

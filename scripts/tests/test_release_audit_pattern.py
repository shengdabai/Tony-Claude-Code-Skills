"""The article privacy pattern must reject internal paths and credential patterns.

History: the shell release_audit_ok grep in daily-ai-news.sh / daily-article.sh once lost
a parenthesis in a privacy pass, so nothing was flagged (PR #12). The daily article now
checks drafts with SENSITIVE in daily-markdown-content.py. This test runs that live
pattern against synthetic samples. Secret-looking samples are built at runtime so the
test file itself never contains one.
"""
import os
from pathlib import Path
import re
from runpy import run_path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "my-config/scripts/daily-markdown-content.py"
NEWS = ROOT / "my-config/scripts/daily-ai-news.sh"
GREP = "/usr/bin/grep"
PATTERN_LINE = re.compile(r"""if grep -Eq '([^']+)' "\$source"; then""")

POSITIVE = {
    "users path": "see " + os.path.join("/", "Users", "example", "notes.md"),
    "volumes path": "copied from " + os.path.join("/", "Volumes", "ExampleDisk", "data"),
    "sk key": "key sk-" + "A1b2C3d4" * 4,
    "token assignment": "GITHUB_TOKEN=abc",
    "github token": "token ghp_" + "Z9y8X7w6V5u4" * 3,
}
NEGATIVE = {
    "hyphenated prose": "We follow the risk-management-framework-ai-rmf-10 guide.",
    "plain prose": "The token budget for this model is large; see the docs.",
}


class ArticlePrivacyPatternTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pattern = run_path(str(CONTENT))["SENSITIVE"]

    def test_positive_samples_are_flagged(self):
        for name, sample in POSITIVE.items():
            with self.subTest(sample=name):
                self.assertTrue(self.pattern.search(sample), f"not flagged: {name}")

    def test_negative_samples_pass(self):
        for name, sample in NEGATIVE.items():
            with self.subTest(sample=name):
                self.assertFalse(self.pattern.search(sample), f"false positive: {name}")


class NewsReleaseAuditPatternTests(unittest.TestCase):
    """daily-ai-news.sh still checks drafts with the shell release_audit_ok grep."""

    def setUp(self):
        text = NEWS.read_text()
        start = text.index("release_audit_ok() {")
        matches = PATTERN_LINE.findall(text[start:text.index("\n}\n", start)])
        self.assertEqual(len(matches), 1, matches)
        self.pattern = matches[0]
        if not os.access(GREP, os.X_OK):
            self.skipTest(f"{GREP} not available")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def grep(self, sample):
        path = Path(self.temp.name) / "sample.md"
        path.write_text(f"# Title\n\n{sample}\n")
        return subprocess.run([GREP, "-Eq", self.pattern, str(path)], capture_output=True, text=True)

    def test_well_formed_and_flags(self):
        self.assertNotIn("<external-disk>", self.pattern)
        ok = self.grep("harmless text")
        self.assertEqual((ok.returncode, ok.stderr), (1, ""))
        for name, sample in POSITIVE.items():
            with self.subTest(sample=name):
                self.assertEqual(self.grep(sample).returncode, 0, name)
        for name, sample in NEGATIVE.items():
            with self.subTest(sample=name):
                self.assertEqual(self.grep(sample).returncode, 1, name)


if __name__ == "__main__":
    unittest.main()

"""Public text check: README.md and the comments in .github/workflows/*.yml must stay verification-only.

Fails on scheduling, runbook and hosting-vendor wording, and on em or en dashes. Workflow triggers and
steps themselves (for example the `cron:` keys under `schedule:`) are not comments and are not checked.
Standard library only, no network.

  python3 -m unittest discover -s tests
"""
import glob, os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Case-insensitive substrings. Dashes are matched literally.
BANNED_WORDS = ["cron", "cloudflare", "worker", "by hand", "backfill"]
BANNED_CHARS = {"—": "em dash", "–": "en dash"}


def yaml_comments(text):
    """Yield (line_no, comment) for every YAML or shell comment in a workflow file.

    A comment starts at a `#` that is at the start of a line or follows whitespace, and is not inside a
    single- or double-quoted string. This also covers `#` comments inside `run: |` shell blocks, which
    are just as public.
    """
    for n, line in enumerate(text.splitlines(), 1):
        quote = None
        for i, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
            elif ch == "#" and (i == 0 or line[i - 1].isspace()):
                yield n, line[i:]
                break


def problems(text):
    low = text.lower()
    found = [repr(w) for w in BANNED_WORDS if w in low]
    found += [name for ch, name in BANNED_CHARS.items() if ch in text]
    return found


class TestCommentExtraction(unittest.TestCase):
    def test_extracts_full_line_inline_and_shell_comments(self):
        text = (
            "name: x  # inline\n"
            "# full line\n"
            "    - cron: \"1 2 * * *\"\n"
            "        run: |\n"
            "          # shell comment\n"
            "          echo \"a # not a comment\" ${{ x }}\n"
            "          url=a#b\n"
        )
        got = [c for _, c in yaml_comments(text)]
        self.assertEqual(got, ["# inline", "# full line", "# shell comment"])

    def test_problems_flags_each_banned_term(self):
        for bad in ["Cron slot", "CLOUDFLARE", "the Worker", "run it by hand", "Backfill", "a — b", "1–2"]:
            self.assertTrue(problems(bad), bad)
        self.assertEqual(problems("Verify with verify.py and OpenTimestamps - plain hyphen is fine."), [])


class TestPublicText(unittest.TestCase):
    def test_readme_is_clean(self):
        path = os.path.join(ROOT, "README.md")
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        bad = [f"README.md:{n}: {', '.join(p)}: {line.strip()}"
               for n, line in enumerate(lines, 1) if (p := problems(line))]
        self.assertEqual(bad, [], "README.md must stay verification-only:\n" + "\n".join(bad))

    def test_workflow_comments_are_clean(self):
        files = sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml")))
        self.assertTrue(files, "no workflow files found")
        bad = []
        for path in files:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            rel = os.path.relpath(path, ROOT)
            bad += [f"{rel}:{n}: {', '.join(p)}: {c}" for n, c in yaml_comments(text) if (p := problems(c))]
        self.assertEqual(bad, [], "workflow comments must not carry operational notes:\n" + "\n".join(bad))

    def test_workflows_have_no_dashes_anywhere(self):
        for path in sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml"))):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for ch, name in BANNED_CHARS.items():
                self.assertNotIn(ch, text, f"{os.path.relpath(path, ROOT)} contains an {name}")


if __name__ == "__main__":
    unittest.main()

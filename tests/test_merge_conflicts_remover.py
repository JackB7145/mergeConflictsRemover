import argparse
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import merge_conflicts_remover as mcr  # noqa: E402

SIMPLE = """{
<<<<<<< HEAD
    "key": "ours",
=======
    "key": "theirs",
>>>>>>> feature/login
    "other": 1
}
"""


def cli(**kw):
    return argparse.Namespace(**{"keep": None, "ours": None, "theirs": None, **kw})


class ResolveText(unittest.TestCase):
    def test_keeps_ours_by_default_with_any_branch_names(self):
        res = mcr.resolve_text(SIMPLE, mcr.Settings())
        self.assertEqual(json.loads(res.text), {"key": "ours", "other": 1})
        self.assertEqual(res.resolved, 1)

    def test_keeps_theirs(self):
        res = mcr.resolve_text(SIMPLE, mcr.Settings(keep="theirs"))
        self.assertEqual(json.loads(res.text)["key"], "theirs")

    def test_diff3_base_section_is_dropped(self):
        text = "a\n<<<<<<< HEAD\nours\n||||||| merged common ancestors\nbase\n=======\ntheirs\n>>>>>>> dev\nb\n"
        self.assertEqual(mcr.resolve_text(text, mcr.Settings()).text, "a\nours\nb\n")
        self.assertEqual(mcr.resolve_text(text, mcr.Settings(keep="theirs")).text, "a\ntheirs\nb\n")

    def test_multiple_blocks_and_crlf_preserved(self):
        text = "x\r\n<<<<<<< HEAD\r\n1\r\n=======\r\n2\r\n>>>>>>> dev\r\ny\r\n<<<<<<< HEAD\r\n3\r\n=======\r\n4\r\n>>>>>>> dev\r\n"
        res = mcr.resolve_text(text, mcr.Settings(keep="theirs"))
        self.assertEqual(res.text, "x\r\n2\r\ny\r\n4\r\n")
        self.assertEqual(res.resolved, 2)

    def test_branch_filter_leaves_other_blocks_untouched(self):
        text = "<<<<<<< HEAD\na\n=======\nb\n>>>>>>> dev\n<<<<<<< HEAD\nc\n=======\nd\n>>>>>>> other\n"
        res = mcr.resolve_text(text, mcr.Settings(theirs="dev"))
        self.assertTrue(res.text.startswith("a\n<<<<<<< HEAD\nc\n"))
        self.assertEqual((res.resolved, res.skipped), (1, [6]))

    def test_label_with_commit_message_matches_first_word(self):
        text = "<<<<<<< HEAD\na\n=======\nb\n>>>>>>> 1a2b3c4 (Add login)\n"
        self.assertEqual(mcr.resolve_text(text, mcr.Settings(theirs="1a2b3c4")).text, "a\n")

    def test_empty_side(self):
        text = "<<<<<<< HEAD\n=======\nb\n>>>>>>> dev\n"
        self.assertEqual(mcr.resolve_text(text, mcr.Settings()).text, "")

    def test_separator_inside_content_is_not_a_marker(self):
        text = "<<<<<<< HEAD\n======= heading\n=======\nb\n>>>>>>> dev\n"
        self.assertEqual(mcr.resolve_text(text, mcr.Settings()).text, "======= heading\n")

    def test_unclosed_block_raises(self):
        with self.assertRaises(mcr.ConflictError):
            mcr.resolve_text("<<<<<<< HEAD\na\n=======\nb\n", mcr.Settings())

    def test_no_conflicts_is_unchanged(self):
        self.assertEqual(mcr.resolve_text("plain\ntext", mcr.Settings()).text, "plain\ntext")


class SettingsPrecedence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_file(self):
        (self.dir / ".mcr.toml").write_text('keep = "theirs"\nours = "feature-branch"\ntheirs = "dev-branch"\n')
        with mock.patch.dict(os.environ, {}, clear=True):
            s = mcr.load_settings(cli(), self.dir)
        self.assertEqual((s.keep, s.ours, s.theirs), ("theirs", "feature-branch", "dev-branch"))

    def test_pyproject_tool_table(self):
        (self.dir / "pyproject.toml").write_text('[tool.mcr]\ntheirs = "main"\n')
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(mcr.load_settings(cli(), self.dir).theirs, "main")

    def test_env_beats_config_and_cli_beats_env(self):
        (self.dir / ".mcr.toml").write_text('theirs = "from-config"\n')
        with mock.patch.dict(os.environ, {"MCR_THEIRS": "from-env", "MCR_KEEP": "theirs"}, clear=True):
            self.assertEqual(mcr.load_settings(cli(), self.dir).theirs, "from-env")
            s = mcr.load_settings(cli(theirs="from-cli", keep="ours"), self.dir)
        self.assertEqual((s.theirs, s.keep), ("from-cli", "ours"))


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "config.json"
        self.file.write_text(SIMPLE)
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_main(self, *argv):
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            return mcr.main(list(argv))

    def test_in_place(self):
        self.assertEqual(self.run_main(str(self.file), "--keep", "theirs"), 0)
        self.assertEqual(json.loads(self.file.read_text())["key"], "theirs")

    def test_dry_run_and_check_do_not_write(self):
        self.assertEqual(self.run_main(str(self.file), "--dry-run"), 0)
        self.assertEqual(self.run_main(str(self.file), "--check"), 1)
        self.assertEqual(self.file.read_text(), SIMPLE)

    def test_output_file(self):
        out = Path(self.tmp.name) / "out.json"
        self.assertEqual(self.run_main(str(self.file), "-o", str(out)), 0)
        self.assertEqual(json.loads(out.read_text())["key"], "ours")
        self.assertEqual(self.file.read_text(), SIMPLE)

    def test_unmatched_branch_exit_code(self):
        self.assertEqual(self.run_main(str(self.file), "--theirs", "nope"), 1)


class RealGitMerge(unittest.TestCase):
    def test_resolves_conflicts_git_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            def git(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp,
                               check=True, capture_output=True)
            git("init", "-q", "-b", "dev-branch")
            Path(tmp, "f.txt").write_text("line\n")
            git("add", "."); git("commit", "-qm", "base")
            git("checkout", "-qb", "feature-branch")
            Path(tmp, "f.txt").write_text("feature\n"); git("commit", "-qam", "feature")
            git("checkout", "-q", "dev-branch")
            Path(tmp, "f.txt").write_text("dev\n"); git("commit", "-qam", "dev")
            subprocess.run(["git", "merge", "feature-branch"], cwd=tmp, capture_output=True)
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with mock.patch.dict(os.environ, {}, clear=True), mock.patch("sys.stdout"):
                    code = mcr.main(["--keep", "theirs", "--stage"])
                remaining = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"],
                                           capture_output=True, text=True).stdout
            finally:
                os.chdir(cwd)
            self.assertEqual(code, 0)
            self.assertEqual(Path(tmp, "f.txt").read_text(), "feature\n")
            self.assertEqual(remaining, "")


if __name__ == "__main__":
    unittest.main()

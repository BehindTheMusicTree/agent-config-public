import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "migrate-plans.sh"


def run(*args, cwd=None, home=None):
    env = {**os.environ, "HOME": str(home)} if home else None
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout


class MigratePlansTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / "myrepo"
        run("git", "init", "-q", "-b", "main", str(self.repo))
        run("git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-q", "--allow-empty", "-m", "init")
        self.wt = self.root / "wt"
        run("git", "-C", str(self.repo), "worktree", "add", "-q", "-b", "feat/x", str(self.wt))
        plans = self.wt / ".agent-plans"
        (plans / "sub").mkdir(parents=True)
        (plans / "a.md").write_text("a")
        (plans / "sub" / "b.md").write_text("b")
        (plans / ".gitignore").write_text("*\n")
        self.home = self.root / "home"
        self.home.mkdir()
        self.common = Path(run("git", "-C", str(self.repo), "rev-parse", "--path-format=absolute",
                               "--git-common-dir").strip())
        digest = subprocess.run(
            ["git", "hash-object", "--stdin"], input=str(self.common), check=True,
            capture_output=True, text=True).stdout.strip()[:12]
        self.store = self.home / ".local" / "share" / "agent-config" / "repos" / digest
        self.dest = self.store / "agent-plans" / "myrepo-feat-x"

    def test_dry_run_changes_nothing(self):
        out = run(str(SCRIPT), str(self.root), home=self.home)
        self.assertIn("mode=dry-run dirs=1 moved=2 kept=0", out)
        self.assertTrue((self.wt / ".agent-plans" / "a.md").exists())
        self.assertFalse(self.dest.exists())

    def test_apply_moves_without_overwriting(self):
        self.dest.mkdir(parents=True)
        (self.dest / "a.md").write_text("existing")
        out = run(str(SCRIPT), "--apply", str(self.root), home=self.home)
        self.assertIn("moved=1 kept=1", out)
        self.assertEqual((self.dest / "a.md").read_text(), "existing")
        self.assertEqual((self.dest / "sub" / "b.md").read_text(), "b")
        self.assertTrue((self.wt / ".agent-plans" / "a.md").exists())

    def test_apply_removes_emptied_directory(self):
        run(str(SCRIPT), "--apply", str(self.root), home=self.home)
        self.assertEqual((self.dest / "a.md").read_text(), "a")
        self.assertFalse((self.wt / ".agent-plans").exists())

    def test_apply_moves_legacy_git_dir_plans_and_recaps(self):
        shutil.rmtree(self.wt / ".agent-plans")
        legacy = self.common / "agent-plans" / "x"
        legacy.mkdir(parents=True)
        (legacy / "a.md").write_text("a")
        (legacy / "keep.md").write_text("new")
        (self.common / "agent-handoff-x.md").write_text("recap")
        (self.store / "agent-plans" / "x").mkdir(parents=True)
        (self.store / "agent-plans" / "x" / "keep.md").write_text("old")
        out = run(str(SCRIPT), "--apply", str(self.root), home=self.home)
        self.assertIn("moved=2 kept=1", out)
        self.assertEqual((self.store / "agent-plans" / "x" / "a.md").read_text(), "a")
        self.assertEqual((self.store / "agent-plans" / "x" / "keep.md").read_text(), "old")
        self.assertEqual((self.store / "agent-handoff-x.md").read_text(), "recap")
        self.assertFalse((self.common / "agent-handoff-x.md").exists())
        self.assertTrue((legacy / "keep.md").exists())


if __name__ == "__main__":
    unittest.main()

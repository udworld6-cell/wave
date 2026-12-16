"""Tests for the GitHub engine, using a local bare git repo as the remote.

Run:  python3 -m unittest discover -s tests -v
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import config, github  # noqa: E402


def run_git(*args, cwd=None):
    return subprocess.run(
        ["git"] + list(args), cwd=cwd, capture_output=True, text=True, check=True
    )


class GithubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="wave-gh-"))
        cls.bare = cls.root / "remote.git"
        run_git("init", "--bare", "-b", "main", str(cls.bare))
        seed = cls.root / "seed"
        run_git("clone", str(cls.bare), str(seed))
        (seed / "README.md").write_text("# Demo repo\n", encoding="utf-8")
        (seed / "app.py").write_text("print('hello')\n", encoding="utf-8")
        run_git("config", "user.email", "wave@test.local", cwd=seed)
        run_git("config", "user.name", "WAVE Test", cwd=seed)
        run_git("add", ".", cwd=seed)
        run_git("commit", "-m", "init", cwd=seed)
        run_git("push", "-u", "origin", "main", cwd=seed)

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-gh-test-"))
        self._data = config.DATA_DIR
        self._log = config.LOG_FILE
        self._vault = config.VAULT_FILE
        config.DATA_DIR = self.temp
        config.LOG_FILE = self.temp / "actions.log"
        config.VAULT_FILE = self.temp / "vault.json"
        quiet = mock.patch.object(github.console, "say", lambda *a, **k: None)
        quiet.start()
        self.addCleanup(quiet.stop)

    def tearDown(self):
        config.DATA_DIR = self._data
        config.LOG_FILE = self._log
        config.VAULT_FILE = self._vault

    def clone_repo(self, name="work"):
        folder = self.temp / name
        github.clone(str(self.bare), str(folder))
        run_git("config", "user.email", "wave@test.local", cwd=folder)
        run_git("config", "user.name", "WAVE Test", cwd=folder)
        return folder

    # -- repo parsing ------------------------------------------------
    def test_parse_owner_repo(self):
        info = github.parse_repo("octocat/Hello-World")
        self.assertEqual(info["owner"], "octocat")
        self.assertEqual(info["name"], "Hello-World")
        self.assertEqual(info["url"], "https://github.com/octocat/Hello-World.git")

    def test_parse_https_url(self):
        info = github.parse_repo("https://github.com/owner/repo.git")
        self.assertEqual(info["name"], "repo")
        self.assertEqual(info["url"], "https://github.com/owner/repo.git")

    def test_parse_local_path(self):
        info = github.parse_repo(str(self.bare))
        self.assertTrue(info["url"].startswith("file:"))
        self.assertEqual(info["name"], "remote")

    def test_bad_repo_format(self):
        with self.assertRaises(github.GithubError):
            github.parse_repo("not a repo")

    # -- branch safety -----------------------------------------------
    def test_branch_name_format(self):
        name = github.branch_name("APK version 1.3 kar do", "calculator")
        self.assertTrue(name.startswith("wave/"))
        self.assertRegex(name, r"^wave/[a-z0-9-]+-\d{8}$")

    def test_protected_branches_refused(self):
        for bad in ("main", "master", "MAIN"):
            with self.assertRaises(github.GithubError):
                github.assert_safe_branch(bad)

    def test_wave_branch_allowed(self):
        self.assertEqual(github.assert_safe_branch("wave/fix-20261214"),
                         "wave/fix-20261214")

    # -- clone and read ----------------------------------------------
    def test_public_clone_without_token(self):
        folder = self.clone_repo()
        self.assertTrue((folder / ".git").is_dir())
        self.assertTrue((folder / "README.md").is_file())
        config_text = (folder / ".git" / "config").read_text(encoding="utf-8")
        self.assertNotIn("ghp_", config_text)
        self.assertNotIn("@github.com", config_text)

    def test_tree_search_read(self):
        folder = self.clone_repo()
        root, listing = github.tree(str(folder))
        self.assertIn("app.py", listing)
        _root, hits = github.search(str(folder), "hello")
        self.assertEqual(hits[0]["file"], "app.py")
        text = github.read_file(str(folder), "app.py")
        self.assertIn("print", text)

    def test_read_outside_repo_refused(self):
        folder = self.clone_repo()
        with self.assertRaises(github.GithubError):
            github.read_file(str(folder), "../../etc/passwd")

    def test_not_a_repo(self):
        plain = self.temp / "plain"
        plain.mkdir()
        with self.assertRaises(github.GithubError):
            github.tree(str(plain))

    # -- commit and push safety --------------------------------------
    def test_no_commit_without_yes(self):
        folder = self.clone_repo()
        (folder / "README.md").write_text("# Demo repo\nnaya\n", encoding="utf-8")
        files = github.changed_files(folder)
        self.assertEqual(files, ["README.md"])
        branch = github.make_branch(folder, "readme badlo")
        self.assertTrue(branch.startswith("wave/"))
        with mock.patch.object(github.pc, "confirm", return_value=False) as asked:
            result = github.commit_and_push(folder, branch, files, "readme badlo")
        asked.assert_called_once()
        self.assertFalse(result["committed"])
        self.assertEqual(result["reason"], "cancelled")
        log = run_git("log", "--oneline", cwd=folder).stdout.strip().splitlines()
        self.assertEqual(len(log), 1)
        self.assertIn("naya", (folder / "README.md").read_text(encoding="utf-8"))

    def test_commit_without_token_stays_local(self):
        folder = self.clone_repo()
        (folder / "README.md").write_text("# Demo repo\nbadla\n", encoding="utf-8")
        files = github.changed_files(folder)
        branch = github.make_branch(folder, "readme badlo")
        with mock.patch.object(github.pc, "confirm", return_value=True):
            result = github.commit_and_push(folder, branch, files, "readme badlo")
        self.assertTrue(result["committed"])
        self.assertFalse(result["pushed"])
        self.assertEqual(result["reason"], "no token")
        branches = run_git("branch", "--list", cwd=folder).stdout
        self.assertIn(branch, branches)

    def test_push_after_yes_reaches_remote(self):
        folder = self.clone_repo()
        (folder / "app.py").write_text("print('bye')\n", encoding="utf-8")
        files = github.changed_files(folder)
        branch = github.make_branch(folder, "app badlo")
        with mock.patch.object(github.pc, "confirm", return_value=True), \
                mock.patch.object(github, "load_token", return_value="ghp_fake"):
            result = github.commit_and_push(folder, branch, files, "app badlo")
        self.assertTrue(result["committed"])
        self.assertTrue(result["pushed"])
        remote_branches = run_git("branch", "--list", cwd=self.bare).stdout
        self.assertIn(branch, remote_branches)
        config_text = (folder / ".git" / "config").read_text(encoding="utf-8")
        self.assertNotIn("ghp_fake", config_text)

    def test_stage_only_changed_files(self):
        folder = self.clone_repo()
        (folder / "new.txt").write_text("naya\n", encoding="utf-8")
        files = github.changed_files(folder)
        self.assertEqual(files, ["new.txt"])
        branch = github.make_branch(folder, "naya file")
        with mock.patch.object(github.pc, "confirm", return_value=True):
            github.commit_and_push(folder, branch, files, "naya file")
        committed = run_git("show", "--name-only", "--pretty=", "HEAD",
                            cwd=folder).stdout.split()
        self.assertEqual(committed, ["new.txt"])

    def test_commit_uses_github_identity_when_missing(self):
        folder = self.temp / "noident"
        github.clone(str(self.bare), str(folder))
        (folder / "README.md").write_text("badla\n", encoding="utf-8")
        files = github.changed_files(folder)
        branch = github.make_branch(folder, "no identity")
        with mock.patch.object(github.pc, "confirm", return_value=True), \
                mock.patch.object(github, "load_token", return_value="ghp_x"), \
                mock.patch.object(github, "api_get",
                                  return_value=({"login": "udtest"}, {})):
            result = github.commit_and_push(folder, branch, files, "no identity")
        self.assertTrue(result["committed"])
        email = run_git("config", "user.email", cwd=folder).stdout.strip()
        self.assertEqual(email, "udtest@users.noreply.github.com")

    def test_detect_check_node(self):
        folder = self.temp / "node"
        folder.mkdir()
        (folder / "package.json").write_text('{"scripts": {"test": "jest"}}')
        self.assertEqual(github.detect_check(folder), "npm test")

    def test_detect_check_python(self):
        folder = self.temp / "py"
        (folder / "tests").mkdir(parents=True)
        self.assertEqual(github.detect_check(folder), "python -m pytest -q")

    def test_detect_check_make(self):
        folder = self.temp / "mk"
        folder.mkdir()
        (folder / "Makefile").write_text("all:\n\techo hi\ntest:\n\techo test\n")
        self.assertEqual(github.detect_check(folder), "make test")

    def test_detect_check_none(self):
        folder = self.temp / "empty"
        folder.mkdir()
        self.assertIsNone(github.detect_check(folder))

    def test_commit_message_is_short(self):
        message = github.commit_message("APK version 1.3 kar do. Bas.")
        self.assertTrue(message.startswith("WAVE: "))
        self.assertNotIn("\n", message)
        self.assertLessEqual(len(message), 130)

    # -- git missing -------------------------------------------------
    def test_missing_git_gives_install_lines(self):
        with mock.patch.object(github.shutil, "which", return_value=None):
            with self.assertRaises(github.GithubError) as caught:
                github.require_git()
        fix = str(caught.exception.fix)
        self.assertIn("winget", fix)
        self.assertIn("brew", fix)
        self.assertIn("apt", fix)

    def test_missing_token_for_list(self):
        with self.assertRaises(github.GithubError) as caught:
            github.list_repos()
        self.assertIn("token", str(caught.exception).lower())


if __name__ == "__main__":
    unittest.main()

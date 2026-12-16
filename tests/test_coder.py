"""Tests for Phase 13, part A: Plan/Act, file edits with diff + approval,
run_command with live output/timeout, safety blocks and the fix loop.

No display, no network: a temporary workspace and fake approvers are used.
"""

import io
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import agent, cli, coder, config, gui_core, store  # noqa: E402
from wave.providers.base import ToolCall, ToolTurn  # noqa: E402

PY = '"{0}"'.format(sys.executable)


class CoderBase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-coder-"))
        self.ws = self.temp / "project"
        self.ws.mkdir()
        self.outside = self.temp / "outside.txt"
        self.outside.write_text("bahar wali file", encoding="utf-8")
        self._saved = (config.DATA_DIR, config.LOG_FILE)
        config.DATA_DIR = self.temp / "data"
        config.DATA_DIR.mkdir()
        config.LOG_FILE = config.DATA_DIR / "actions.log"
        coder.reset(self.ws)
        self.proposals = []

    def tearDown(self):
        config.DATA_DIR, config.LOG_FILE = self._saved
        coder.reset()
        shutil.rmtree(self.temp, ignore_errors=True)

    def act(self):
        coder.set_mode("act")

    def approver(self, answer=True):
        def decide(proposal):
            self.proposals.append(proposal)
            return answer
        coder.set_approver(decide)
        return decide

    def write(self, relative, text):
        path = self.ws / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class ModeTests(CoderBase):
    def test_default_is_plan(self):
        self.assertEqual(coder.mode(), "plan")
        self.assertTrue(coder.is_plan())
        self.assertFalse(coder.auto())
        self.assertEqual(coder.workspace(), self.ws.resolve())

    def test_mode_switch(self):
        coder.set_mode("act")
        self.assertEqual(coder.mode(), "act")
        self.assertFalse(coder.is_plan())
        coder.set_mode("plan")
        self.assertEqual(coder.mode(), "plan")
        with self.assertRaises(coder.CoderError):
            coder.set_mode("turbo")

    def test_plan_blocks_changes_but_reads_work(self):
        self.write("a.txt", "hello\n")
        self.assertIn("Plan mode", coder.dispatch(
            "write_file", {"path": "b.txt", "content": "x"}))
        self.assertIn("Plan mode", coder.dispatch(
            "edit_file", {"path": "a.txt", "old": "hello", "new": "bye"}))
        self.assertIn("Plan mode", coder.dispatch(
            "run_command", {"command": "echo hi"}))
        self.assertFalse((self.ws / "b.txt").exists())
        self.assertEqual((self.ws / "a.txt").read_text(), "hello\n")
        self.assertIn("hello", coder.dispatch("read_file", {"path": "a.txt"}))
        self.assertIn("a.txt", coder.dispatch("list_files", {}))
        self.assertIn("a.txt", coder.dispatch("search_code", {"query": "hell"}))

    def test_act_allows_edit_with_approval(self):
        path = self.write("a.txt", "old line\n")
        self.act()
        self.approver(True)
        result = coder.dispatch(
            "edit_file", {"path": "a.txt", "old": "old", "new": "new"})
        self.assertIn("OK", result)
        self.assertEqual(path.read_text(), "new line\n")

    def test_mode_message_and_reset(self):
        self.assertIn("Current mode: PLAN", coder.mode_message())
        coder.set_mode("act")
        coder.set_auto(True)
        self.assertIn("Current mode: ACT", coder.mode_message())
        coder.reset(self.ws)
        self.assertEqual(coder.mode(), "plan")
        self.assertFalse(coder.auto())


class DiffTests(CoderBase):
    def test_unified_diff_old_and_new(self):
        diff = coder.make_diff("line one\nold\nend\n", "line one\nnew\nend\n",
                               "a.txt")
        self.assertIn("--- a/a.txt", diff)
        self.assertIn("+++ b/a.txt", diff)
        self.assertIn("-old", diff)
        self.assertIn("+new", diff)
        self.assertIn(" line one", diff)

    def test_diff_tags(self):
        self.assertEqual(coder.diff_tag("--- a/x"), "diff_head")
        self.assertEqual(coder.diff_tag("+++ b/x"), "diff_head")
        self.assertEqual(coder.diff_tag("-old"), "diff_del")
        self.assertEqual(coder.diff_tag("+new"), "diff_add")
        self.assertEqual(coder.diff_tag("@@ -1 +1 @@"), "diff_hunk")
        self.assertEqual(coder.diff_tag(" same"), "diff_ctx")

    def test_color_diff_red_green_and_plain(self):
        diff = "--- a/x\n+++ b/x\n-old\n+new\n same"
        colored = coder.color_diff(diff, enabled=True)
        self.assertIn("\033[31m-old\033[0m", colored)
        self.assertIn("\033[32m+new\033[0m", colored)
        plain = coder.color_diff(diff, enabled=False)
        self.assertEqual(plain, diff)
        self.assertNotIn("\033[", plain)

    def test_long_diff_is_cut(self):
        old = "\n".join("old {0}".format(i) for i in range(500))
        new = "\n".join("new {0}".format(i) for i in range(500))
        diff = coder.make_diff(old, new, "big.txt")
        self.assertIn("(diff kata)", diff)
        self.assertLessEqual(len(diff.splitlines()),
                             coder.MAX_DIFF_LINES + 1)

    def test_default_approver_shows_diff_and_asks_exact(self):
        proposal = {
            "kind": "edit",
            "title": "Edit file: a.txt",
            "diffs": [{"path": "a.txt",
                       "diff": "--- a/a.txt\n+++ b/a.txt\n-old\n+new"}],
            "prompt": "Apply this change? (yes/no)",
        }
        prompts = []

        def fake_input(prompt):
            prompts.append(prompt)
            return "yes"

        out = io.StringIO()
        with mock.patch("builtins.input", fake_input), \
                redirect_stdout(out):
            ok = coder.default_approver(proposal)
        self.assertTrue(ok)
        self.assertEqual(prompts, ["Apply this change? (yes/no) "])
        text = out.getvalue()
        self.assertIn("File: a.txt", text)
        self.assertIn("-old", text)
        self.assertIn("+new", text)

        with mock.patch("builtins.input", lambda _p: "no"), \
                redirect_stdout(io.StringIO()):
            self.assertFalse(coder.default_approver(proposal))
        with mock.patch("builtins.input", lambda _p: "haan"), \
                redirect_stdout(io.StringIO()):
            self.assertFalse(coder.default_approver(proposal))


class EditApprovalTests(CoderBase):
    def test_edit_file_replaces_all_places_after_approval(self):
        path = self.write("app.py", "x = 1\nprint(x)\nx = 1\n")
        self.act()
        self.approver(True)
        result = coder.dispatch(
            "edit_file", {"path": "app.py", "old": "x = 1", "new": "x = 2"})
        self.assertIn("OK", result)
        self.assertIn("2 jagah", result)
        self.assertEqual(path.read_text(), "x = 2\nprint(x)\nx = 2\n")
        self.assertEqual(len(self.proposals), 1)
        proposal = self.proposals[0]
        self.assertEqual(proposal["prompt"], "Apply this change? (yes/no)")
        self.assertEqual(proposal["diffs"][0]["path"], str(path.resolve()))
        self.assertIn("-x = 1", proposal["diffs"][0]["diff"])
        self.assertIn("+x = 2", proposal["diffs"][0]["diff"])

    def test_reject_leaves_file_untouched(self):
        path = self.write("app.py", "old text\n")
        self.act()
        self.approver(False)
        result = coder.dispatch(
            "edit_file", {"path": "app.py", "old": "old", "new": "new"})
        self.assertIn("Cancelled", result)
        self.assertEqual(path.read_text(), "old text\n")
        self.assertEqual(len(self.proposals), 1)

    def test_old_text_missing_is_clean_error(self):
        path = self.write("app.py", "hello\n")
        self.act()
        self.approver(True)
        result = coder.dispatch(
            "edit_file", {"path": "app.py", "old": "nope", "new": "yes"})
        self.assertIn("Error:", result)
        self.assertIn("nahi mila", result)
        self.assertEqual(path.read_text(), "hello\n")
        self.assertEqual(self.proposals, [])

    def test_replace_all_false_changes_one_place(self):
        path = self.write("app.py", "x\nx\nx\n")
        self.act()
        self.approver(True)
        coder.dispatch("edit_file", {"path": "app.py", "old": "x",
                                     "new": "y", "replace_all": False})
        self.assertEqual(path.read_text(), "y\nx\nx\n")

    def test_write_file_new_and_reject(self):
        self.act()
        self.approver(False)
        result = coder.dispatch(
            "write_file", {"path": "new.txt", "content": "hello\n"})
        self.assertIn("Cancelled", result)
        self.assertFalse((self.ws / "new.txt").exists())
        self.assertEqual(self.proposals[0]["kind"], "write")
        self.assertIn("+hello", self.proposals[0]["diffs"][0]["diff"])

        self.approver(True)
        result = coder.dispatch(
            "write_file", {"path": "sub/new.txt", "content": "hello\n"})
        self.assertIn("OK", result)
        self.assertEqual((self.ws / "sub" / "new.txt").read_text(), "hello\n")

    def test_write_file_overwrite_shows_old_and_new(self):
        path = self.write("a.txt", "old\n")
        self.act()
        self.approver(True)
        coder.dispatch("write_file", {"path": "a.txt", "content": "new\n"})
        diff = self.proposals[0]["diffs"][0]["diff"]
        self.assertIn("-old", diff)
        self.assertIn("+new", diff)
        self.assertEqual(path.read_text(), "new\n")

    def test_auto_approve_skips_approval(self):
        path = self.write("a.txt", "old\n")
        self.act()
        coder.set_auto(True)
        called = []
        coder.set_approver(lambda p: called.append(p) or False)
        result = coder.dispatch(
            "edit_file", {"path": "a.txt", "old": "old", "new": "new"})
        self.assertIn("OK", result)
        self.assertEqual(called, [])
        self.assertEqual(path.read_text(), "new\n")


class MultiFileTests(CoderBase):
    def test_multi_file_one_plan_approve_all(self):
        first = self.write("a.txt", "one\n")
        second = self.write("sub/b.txt", "two\n")
        self.act()
        self.approver(True)
        edits = [
            {"path": "a.txt", "old": "one", "new": "ONE"},
            {"path": "sub/b.txt", "old": "two", "new": "TWO"},
            {"path": "a.txt", "old": "ONE", "new": "ONE!"},
        ]
        result = coder.edit_files(edits)
        self.assertIn("2 file(s)", result)
        self.assertEqual(first.read_text(), "ONE!\n")
        self.assertEqual(second.read_text(), "TWO\n")
        self.assertEqual(len(self.proposals), 1)
        proposal = self.proposals[0]
        self.assertEqual(len(proposal["diffs"]), 2)
        paths = [entry["path"] for entry in proposal["diffs"]]
        self.assertEqual(paths, [str(first.resolve()), str(second.resolve())])
        self.assertIn("+ONE!", proposal["diffs"][0]["diff"])
        self.assertIn("+TWO", proposal["diffs"][1]["diff"])

    def test_multi_file_reject_changes_nothing(self):
        first = self.write("a.txt", "one\n")
        second = self.write("sub/b.txt", "two\n")
        self.act()
        self.approver(False)
        result = coder.edit_files([
            {"path": "a.txt", "old": "one", "new": "ONE"},
            {"path": "sub/b.txt", "old": "two", "new": "TWO"},
        ])
        self.assertIn("Cancelled", result)
        self.assertEqual(first.read_text(), "one\n")
        self.assertEqual(second.read_text(), "two\n")

    def test_multi_file_bad_edit_changes_nothing(self):
        first = self.write("a.txt", "one\n")
        self.act()
        self.approver(True)
        with self.assertRaises(coder.CoderError):
            coder.edit_files([
                {"path": "a.txt", "old": "one", "new": "ONE"},
                {"path": "a.txt", "old": "missing", "new": "X"},
            ])
        self.assertEqual(first.read_text(), "one\n")
        self.assertEqual(self.proposals, [])


class FileToolTests(CoderBase):
    def test_read_file_offset_and_limit(self):
        lines = "".join("line {0}\n".format(i) for i in range(1, 11))
        self.write("big.txt", lines)
        result = coder.dispatch("read_file",
                                {"path": "big.txt", "offset": 3, "limit": 2})
        self.assertIn("lines 3-4 of 10", result)
        self.assertIn("    3: line 3", result)
        self.assertIn("    4: line 4", result)
        self.assertNotIn("line 2", result)
        self.assertNotIn("line 5", result)
        self.assertIn("line 10", coder.dispatch("read_file",
                                                {"path": "big.txt"}))

    def test_read_file_missing_and_empty(self):
        self.assertIn("Error:", coder.dispatch("read_file", {"path": "no.txt"}))
        self.write("empty.txt", "")
        self.assertIn("(khali)", coder.dispatch("read_file",
                                                {"path": "empty.txt"}))

    def test_list_files_skips_noise_and_private(self):
        self.write("a.py", "print(1)")
        self.write("sub/b.txt", "hi")
        self.write(".env", "SECRET=1")
        self.write(".git/config", "x")
        self.write("__pycache__/a.pyc", "x")
        result = coder.dispatch("list_files", {})
        self.assertIn("[file] a.py", result)
        self.assertIn("[dir ] sub/", result)
        self.assertIn("sub/b.txt", result)
        self.assertNotIn(".env", result)
        self.assertNotIn(".git", result)
        self.assertNotIn("__pycache__", result)

    def test_search_code_finds_and_skips_private(self):
        self.write("a.py", "def hello():\n    return 'needle'\n")
        self.write("sub/b.py", "# NEEDLE here\n")
        self.write(".env", "NEEDLE=secret\n")
        self.write("key.pem", "NEEDLE\n")
        result = coder.dispatch("search_code", {"query": "needle"})
        self.assertIn("a.py:2:", result)
        self.assertIn("sub/b.py:1:", result)
        self.assertNotIn(".env", result)
        self.assertNotIn("key.pem", result)
        self.assertIn("0 match", coder.dispatch("search_code",
                                                {"query": "nothinghere"}))
        self.assertIn("Error:", coder.dispatch("search_code", {"query": " "}))

    def test_list_and_search_subfolder(self):
        self.write("sub/a.txt", "alpha")
        self.write("root.txt", "alpha")
        result = coder.dispatch("search_code", {"query": "alpha", "path": "sub"})
        self.assertIn("sub/a.txt", result)
        self.assertNotIn("root.txt", result)


class SafetyTests(CoderBase):
    def test_no_write_outside_workspace(self):
        self.act()
        self.approver(True)
        for name, args in (
            ("write_file", {"path": "../outside.txt", "content": "bad"}),
            ("edit_file", {"path": "../outside.txt", "old": "bahar",
                           "new": "bad"}),
            ("write_file", {"path": str(self.outside), "content": "bad"}),
        ):
            result = coder.dispatch(name, args)
            self.assertIn("Error:", result)
            self.assertIn("bahar", result)
        self.assertEqual(self.outside.read_text(), "bahar wali file")

    def test_no_read_outside_workspace(self):
        for args in (
            {"path": "../outside.txt"},
            {"path": str(self.outside)},
        ):
            result = coder.dispatch("read_file", args)
            self.assertIn("Error:", result)
            self.assertIn("bahar", result)
        self.assertIn("Error:", coder.dispatch("list_files", {"path": ".."}))
        self.assertIn("Error:", coder.dispatch("search_code",
                                               {"query": "bahar", "path": ".."}))
        self.act()
        self.approver(True)
        result = coder.dispatch("run_command",
                                {"command": "echo hi", "folder": ".."})
        self.assertIn("Error:", result)
        self.assertIn("bahar", result)

    def test_no_sensitive_file_read_or_write(self):
        self.write(".env", "API_KEY=sk-test\n")
        self.write("vault.json", "{\"gemini\": \"secret\"}\n")
        self.write("wave_data.json", "{}\n")
        self.write("id_rsa", "PRIVATE KEY\n")
        self.write("cert.pem", "PRIVATE KEY\n")
        self.write("secrets.json", "{}\n")
        self.act()
        self.approver(True)
        for name in (".env", "vault.json", "wave_data.json", "id_rsa",
                     "cert.pem", "secrets.json"):
            read = coder.dispatch("read_file", {"path": name})
            self.assertIn("Error:", read, name)
            self.assertIn("private file", read, name)
            self.assertNotIn("sk-test", read)
            self.assertNotIn("PRIVATE KEY", read)
            written = coder.dispatch(
                "write_file", {"path": name, "content": "changed"})
            self.assertIn("Error:", written, name)
            self.assertEqual((self.ws / name).read_text() != "changed", True)
        self.assertEqual((self.ws / ".env").read_text(), "API_KEY=sk-test\n")
        self.assertEqual(self.proposals, [])

    def test_wave_data_dir_is_blocked(self):
        path = config.DATA_DIR / "notes.json"
        path.write_text("secret", encoding="utf-8")
        coder.reset(self.temp)
        self.act()
        self.approver(True)
        result = coder.dispatch("read_file", {"path": "data/notes.json"})
        self.assertIn("Error:", result)
        self.assertIn("private file", result)

    def test_pc_path_tools_guarded_by_workspace(self):
        self.act()
        result = agent.run_tool("make_folder", {"path": "../evil"}, "req")
        self.assertIn("Error:", result)
        self.assertIn("bahar", result)
        self.assertFalse((self.temp / "evil").exists())
        result = agent.run_tool("delete_path", {"path": "../outside.txt"}, "req")
        self.assertIn("Error:", result)
        self.assertIn("bahar", result)
        self.assertTrue(self.outside.exists())

    def test_agent_plan_mode_blocks_mutations(self):
        self.write("a.txt", "hello\n")
        for name, args in (
            ("write_file", {"path": "b.txt", "content": "x"}),
            ("edit_file", {"path": "a.txt", "old": "hello", "new": "bye"}),
            ("run_command", {"command": "echo hi"}),
            ("make_folder", {"path": "newdir"}),
            ("delete_path", {"path": "a.txt"}),
            ("dev_new_project", {"kind": "website", "folder": "x"}),
            ("self_update", {"action": "update"}),
        ):
            result = agent.run_tool(name, args, "req")
            self.assertIn("Plan mode", result, name)
        self.assertEqual((self.ws / "a.txt").read_text(), "hello\n")
        self.assertFalse((self.ws / "b.txt").exists())
        self.assertIn("hello", agent.run_tool(
            "read_file", {"path": "a.txt"}, "req"))
        status = agent.run_tool("self_update", {"action": "status"}, "req")
        self.assertNotIn("Plan mode", status)


class AgentSpecTests(unittest.TestCase):
    def test_tool_names_unique_and_new_tools_present(self):
        names = [spec["function"]["name"] for spec in agent.ALL_TOOL_SPECS]
        self.assertEqual(len(names), len(set(names)))
        for name in ("read_file", "write_file", "edit_file", "list_files",
                     "search_code", "run_command"):
            self.assertIn(name, names)
            self.assertIn(name, coder.HANDLERS)
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 20)
        self.assertIn("Plan/Act", agent.SYSTEM_PROMPT)
        self.assertIn("approval", agent.SYSTEM_PROMPT)
        self.assertIn("3 times", agent.SYSTEM_PROMPT)


class CommandTests(CoderBase):
    def test_run_command_output_live_and_exit(self):
        self.act()
        coder.set_auto(True)
        lines = []
        coder.set_stream(lines.append)
        result = coder.dispatch(
            "run_command",
            {"command": '{0} -c "print(123); print(456)"'.format(PY)})
        self.assertIn("Exit: 0", result)
        self.assertIn("123", result)
        self.assertIn("456", result)
        self.assertIn("123", lines)
        self.assertIn("456", lines)

    def test_run_command_failure_exit_code(self):
        self.act()
        coder.set_auto(True)
        result = coder.dispatch("run_command", {
            "command": '{0} -c "import sys; sys.exit(3)"'.format(PY)})
        self.assertTrue(result.startswith("Exit: 3"))
        self.assertTrue(agent._command_failed("run_command", result))
        self.assertFalse(agent._command_failed("read_file", result))
        self.assertFalse(agent._command_failed(
            "run_command", "Exit: 0\nok"))

    def test_run_command_runs_inside_workspace_folder(self):
        self.act()
        coder.set_auto(True)
        result = coder.dispatch(
            "run_command",
            {"command": '{0} -c "import os; print(os.getcwd())"'.format(PY)})
        self.assertIn("Exit: 0", result)
        self.assertIn(str(self.ws.resolve()), result.replace("\\\\", "\\"))

    def test_run_command_approval_reject_and_approve(self):
        self.act()
        self.write("marker.txt", "before\n")
        self.approver(False)
        result = coder.dispatch("run_command", {
            "command": '{0} -c "open(\'marker.txt\',\'w\').write(\'after\')"'
                       .format(PY)})
        self.assertIn("Cancelled", result)
        self.assertEqual((self.ws / "marker.txt").read_text(), "before\n")
        self.assertEqual(self.proposals[0]["kind"], "command")
        self.assertIn("Command:", "\n".join(self.proposals[0]["preview"]))
        self.assertEqual(self.proposals[0]["prompt"],
                         "Run this command? (yes/no)")
        self.proposals.clear()
        self.approver(True)
        result = coder.dispatch("run_command", {
            "command": '{0} -c "open(\'marker.txt\',\'w\').write(\'after\')"'
                       .format(PY)})
        self.assertIn("Exit: 0", result)
        self.assertEqual((self.ws / "marker.txt").read_text(), "after")

    def test_run_command_timeout(self):
        self.act()
        coder.set_auto(True)
        started = time.time()
        result = coder.dispatch(
            "run_command",
            {"command": '{0} -c "import time; time.sleep(30)"'.format(PY),
             "timeout": 1})
        elapsed = time.time() - started
        self.assertIn("timeout", result)
        self.assertLess(elapsed, 15)
        self.assertTrue(agent._command_failed("run_command", result))

    def test_run_command_refuses_catastrophic(self):
        self.act()
        coder.set_auto(True)
        result = coder.dispatch("run_command", {"command": "rm -rf /"})
        self.assertIn("Refused", result)
        self.assertFalse(agent._command_failed("run_command", result))

    def test_destructive_commands_need_separate_confirm_even_auto(self):
        self.act()
        coder.set_auto(True)
        self.approver(False)
        result = coder.dispatch("run_command", {"command": "git reset --hard"})
        self.assertIn("Cancelled", result)
        self.assertEqual(len(self.proposals), 1)
        proposal = self.proposals[0]
        self.assertTrue(proposal.get("always_confirm"))
        self.assertTrue(proposal.get("destructive"))
        self.assertIn("Destructive", proposal["prompt"])
        self.assertIn("DESTRUCTIVE", proposal["title"])

        self.approver(True)
        result = coder.dispatch("run_command", {"command": "git reset --hard"})
        self.assertIn("Exit:", result)
        self.assertEqual(len(self.proposals), 2)

    def test_destructive_detector(self):
        for command in ("rm -rf build", "del file.txt", "git reset --hard",
                        "format D:", "sudo rm x", "git clean -fd",
                        "drop table users"):
            self.assertTrue(coder.is_destructive(command), command)
        for command in ("echo hello", "git status", "python app.py",
                        "ls -la", "git reset --soft HEAD~1"):
            self.assertFalse(coder.is_destructive(command), command)

    def test_auto_skips_normal_command_approval(self):
        self.act()
        coder.set_auto(True)
        self.approver(False)
        result = coder.dispatch("run_command", {"command": "echo hi"})
        self.assertIn("Exit: 0", result)
        self.assertEqual(self.proposals, [])

    def test_empty_command(self):
        self.act()
        self.assertIn("Error:", coder.dispatch("run_command",
                                               {"command": "  "}))


class FixLoopTests(CoderBase):
    def _bot(self, provider, specs=None):
        bot = object.__new__(agent.Agent)
        bot.provider = provider
        bot.model = "fake-model"
        bot.provider_name = "fake"
        bot.tool_specs = specs or agent.ALL_TOOL_SPECS
        return bot

    def test_fix_loop_stops_after_three_failed_tries(self):
        fail = '{0} -c "import sys; print(\'boom\'); sys.exit(1)"'.format(PY)

        class FakeProvider:
            def __init__(self):
                self.calls = 0
                self.messages_seen = []

            def chat_step(self, messages, tools):
                self.calls += 1
                self.messages_seen.append(len(messages))
                call = ToolCall(
                    "call-{0}".format(self.calls), "run_command",
                    {"command": fail})
                return ToolTurn(
                    "tool", calls=[call],
                    assistant={"role": "assistant", "content": "",
                               "tool_calls": [{"id": call.id,
                                               "type": "function"}]})

        self.act()
        coder.set_auto(True)
        provider = FakeProvider()
        bot = self._bot(provider)
        messages = []
        coder.set_stream(lambda line: messages.append(line))
        answer, history = bot.run("isko fix karo")
        self.assertIn("Fix loop limit", answer)
        self.assertIn("3 try", answer)
        self.assertIn("Exit: 1", answer)
        self.assertEqual(provider.calls, 3)
        tool_messages = [m for m in history if m.get("role") == "tool"]
        self.assertEqual(len(tool_messages), 3)
        self.assertIn("boom", "".join(m.get("content", "")
                                      for m in tool_messages))
        self.assertIn("boom", "".join(messages))

    def test_success_does_not_trigger_limit(self):
        ok = '{0} -c "print(\'done\')"'.format(PY)

        class FakeProvider:
            def __init__(self):
                self.calls = 0

            def chat_step(self, messages, tools):
                self.calls += 1
                if self.calls <= 4:
                    call = ToolCall("c{0}".format(self.calls), "run_command",
                                    {"command": ok})
                    return ToolTurn("tool", calls=[call],
                                    assistant={"role": "assistant",
                                               "content": ""})
                return ToolTurn("text", text="Ho gaya, UD sir.")

        self.act()
        coder.set_auto(True)
        provider = FakeProvider()
        bot = self._bot(provider)
        answer, _history = bot.run("chalao")
        self.assertEqual(answer, "Ho gaya, UD sir.")
        self.assertEqual(provider.calls, 5)

    def test_mode_message_sent_to_provider(self):
        seen = []

        class FakeProvider:
            def chat_step(self, messages, tools):
                seen.append([m.get("content", "") for m in messages])
                return ToolTurn("text", text="Plan: pehle padho.")

        coder.reset(self.ws)
        bot = self._bot(FakeProvider())
        answer, _ = bot.run("kya plan hai?")
        self.assertIn("Plan:", answer)
        joined = "\n".join(seen[0])
        self.assertIn("Current mode: PLAN", joined)
        self.assertIn(str(self.ws.resolve()), joined)


class CliCommandTests(CoderBase):
    def setUp(self):
        super().setUp()
        coder.reset(self.ws)

    def run_cli(self, line):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle(line, store.default_data())
        return code, out.getvalue()

    def test_act_plan_commands(self):
        code, out = self.run_cli("act")
        self.assertEqual(code, 0)
        self.assertEqual(coder.mode(), "act")
        self.assertIn("ACT mode ON", out)
        code, out = self.run_cli("plan")
        self.assertEqual(code, 0)
        self.assertEqual(coder.mode(), "plan")
        self.assertIn("PLAN mode ON", out)
        self.assertIn("PLAN", out)

    def test_auto_command_warning_and_off(self):
        code, out = self.run_cli("auto")
        self.assertEqual(code, 0)
        self.assertFalse(coder.auto())
        self.assertIn("Auto-approve: OFF", out)
        code, out = self.run_cli("auto on")
        self.assertEqual(code, 0)
        self.assertTrue(coder.auto())
        self.assertIn("WARNING", out)
        self.assertIn("Auto-approve ON", out)
        self.assertIn("auto off", out)
        code, out = self.run_cli("auto")
        self.assertIn("Auto-approve: ON", out)
        self.assertIn("Warning", out)
        code, out = self.run_cli("auto off")
        self.assertEqual(code, 0)
        self.assertFalse(coder.auto())
        self.assertIn("OFF", out)
        code, out = self.run_cli("auto maybe")
        self.assertEqual(code, 2)

    def test_work_command_show_and_set(self):
        code, out = self.run_cli("work")
        self.assertEqual(code, 0)
        self.assertIn(str(self.ws.resolve()), out)
        other = self.temp / "other"
        other.mkdir()
        code, out = self.run_cli('work "{0}"'.format(other))
        self.assertEqual(code, 0)
        self.assertEqual(coder.workspace(), other.resolve())
        self.assertIn("Workspace set", out)
        code, out = self.run_cli("work")
        self.assertIn(str(other.resolve()), out)
        code, out = self.run_cli("work does-not-exist-xyz")
        self.assertEqual(code, 1)
        self.assertIn("nahi mila", out)
        self.assertEqual(coder.workspace(), other.resolve())

    def test_help_has_new_commands_and_banner_phase(self):
        code, out = self.run_cli("help")
        for word in ("act", "plan", "auto", "work", "/act", "/plan"):
            self.assertIn(word, out)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)

    def test_auto_approve_flow_allows_edit_without_prompt(self):
        path = self.write("a.txt", "old\n")
        self.run_cli("act")
        self.run_cli("auto on")
        coder.set_approver(lambda p: (_ for _ in ()).throw(
            AssertionError("approver called with auto ON")))
        result = coder.dispatch(
            "edit_file", {"path": "a.txt", "old": "old", "new": "new"})
        self.assertIn("OK", result)
        self.assertEqual(path.read_text(), "new\n")


class GuiLogicTests(CoderBase):
    def test_route_new_slash_commands(self):
        self.assertEqual(gui_core.route("/act"), ("command", "act"))
        self.assertEqual(gui_core.route("/plan"), ("command", "plan"))
        self.assertEqual(gui_core.route("/auto on"),
                         ("command", "auto on"))
        self.assertEqual(gui_core.route("/work /tmp/x"),
                         ("command", "work /tmp/x"))
        self.assertEqual(gui_core.route("/auto"), ("command", "auto"))

    def test_status_shows_mode_and_auto(self):
        data = store.default_data()
        coder.reset(self.ws)
        snapshot = gui_core.status_snapshot(data, chromium="ready")
        self.assertEqual(snapshot["coder"], "PLAN")
        self.assertEqual(snapshot["auto"], "OFF")
        line = gui_core.format_status(snapshot)
        self.assertIn("MODE GUI", line)
        self.assertIn("AGENT PLAN", line)
        self.assertIn("AUTO OFF", line)
        self.assertIn("MODEL not set", line)
        self.assertIn("MEMORY 0", line)
        self.run_cli_line("act")
        self.run_cli_line("auto on")
        snapshot = gui_core.status_snapshot(data)
        self.assertEqual(snapshot["coder"], "ACT")
        self.assertEqual(snapshot["auto"], "ON")
        line = gui_core.format_status(snapshot)
        self.assertIn("AGENT ACT", line)
        self.assertIn("AUTO ON", line)

    def run_cli_line(self, line):
        with redirect_stdout(io.StringIO()):
            cli.handle(line, store.default_data())

    def test_engine_settings_lists_new_commands(self):
        engine = gui_core.GuiEngine(store.default_data(), "pass1234")
        text = engine.settings_text()
        self.assertIn("/act", text)
        self.assertIn("/plan", text)
        self.assertIn("/auto", text)
        self.assertIn("/work", text)

    def test_engine_approval_bridge_approve(self):
        path = self.write("a.txt", "old\n")
        self.act()
        engine = gui_core.GuiEngine(
            store.default_data(), "pass1234", interactive=True)
        try:
            results = []

            def worker():
                results.append(coder.dispatch(
                    "edit_file", {"path": "a.txt", "old": "old",
                                  "new": "new"}))

            thread = threading.Thread(target=worker)
            thread.start()
            event = engine.events.get(timeout=3)
            self.assertEqual(event[0], "approval")
            proposal, box = event[1], event[2]
            self.assertEqual(proposal["kind"], "edit")
            self.assertEqual(proposal["prompt"],
                             "Apply this change? (yes/no)")
            self.assertIn("-old", proposal["diffs"][0]["diff"])
            self.assertIn("+new", proposal["diffs"][0]["diff"])
            box.put(True)
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertIn("OK", results[0])
            self.assertEqual(path.read_text(), "new\n")
            self.assertEqual(engine.poll(), [])
        finally:
            engine.stop()

    def test_engine_approval_bridge_reject(self):
        path = self.write("a.txt", "old\n")
        self.act()
        engine = gui_core.GuiEngine(
            store.default_data(), "pass1234", interactive=True)
        try:
            results = []

            def worker():
                results.append(coder.dispatch(
                    "edit_file", {"path": "a.txt", "old": "old",
                                  "new": "new"}))

            thread = threading.Thread(target=worker)
            thread.start()
            event = engine.events.get(timeout=3)
            self.assertEqual(event[0], "approval")
            event[2].put(False)
            thread.join(3)
            self.assertIn("Cancelled", results[0])
            self.assertEqual(path.read_text(), "old\n")
        finally:
            engine.stop()

    def test_engine_stream_event(self):
        engine = gui_core.GuiEngine(store.default_data(), "pass1234")
        engine._stream_line("hello line")
        event = engine.events.get_nowait()
        self.assertEqual(event, ("stream", "hello line"))

    def test_noninteractive_engine_has_no_approval_bridge(self):
        coder.set_approver(None)
        engine = gui_core.GuiEngine(store.default_data(), "pass1234")
        engine._stream_line("line")
        self.assertEqual(engine.events.get_nowait(), ("stream", "line"))
        self.assertFalse(engine.interactive)

    def test_gui_approval_event_handling_shape(self):
        proposal = {
            "kind": "edit", "title": "Edit file: a.txt",
            "diffs": [{"path": "a.txt",
                       "diff": "--- a/a.txt\n+++ b/a.txt\n-old\n+new"}],
            "prompt": "Apply this change? (yes/no)",
        }
        would_show = []
        for line in proposal["diffs"][0]["diff"].splitlines():
            would_show.append((coder.diff_tag(line), line))
        self.assertIn(("diff_del", "-old"), would_show)
        self.assertIn(("diff_add", "+new"), would_show)
        self.assertIn(("diff_head", "--- a/a.txt"), would_show)


if __name__ == "__main__":
    unittest.main()

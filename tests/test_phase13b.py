"""Tests for Phase 13, part B: checkpoints/undo, rules files, @mentions,
auto-compact, MCP stdio client, and model choice (plus local Ollama).

No display, no network. MCP uses a tiny fake JSON-RPC server script.
"""

import io
import json
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    agent, checkpoints, coder, compact, config, gui_core, mcp, mentions,
    providers, rules, store,
)
from wave.providers.base import ToolTurn  # noqa: E402
from wave.providers.ollama import Ollama  # noqa: E402

HAS_GIT = shutil.which("git") is not None

FAKE_SERVER = r'''
import json, sys

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    method = msg.get("method")
    mid = msg.get("id")
    if mid is None:
        continue
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake", "version": "1"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
            {"name": "echo", "description": "Echo text back",
             "inputSchema": {"type": "object",
                             "properties": {"text": {"type": "string"}},
                             "required": ["text"]},
             "annotations": {"readOnlyHint": True}},
            {"name": "write_note", "description": "Write text to a file",
             "inputSchema": {"type": "object",
                             "properties": {"path": {"type": "string"},
                                            "text": {"type": "string"}}}},
        ]}})
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "echo":
            send({"jsonrpc": "2.0", "id": mid, "result": {"content": [
                {"type": "text", "text": "echo: " + str(args.get("text", ""))}]}})
        elif name == "write_note":
            path = args.get("path")
            text = args.get("text", "")
            try:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(text)
                send({"jsonrpc": "2.0", "id": mid, "result": {"content": [
                    {"type": "text", "text": "saved " + str(path)}]}})
            except Exception as exc:
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True}})
        else:
            send({"jsonrpc": "2.0", "id": mid,
                  "error": {"code": -32601, "message": "unknown tool"}})
    else:
        send({"jsonrpc": "2.0", "id": mid,
              "error": {"code": -32601, "message": "unknown method"}})
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave13b-"))
        self.ws = self.temp / "ws"
        self.ws.mkdir()
        self.outside = self.temp / "outside.txt"
        self.outside.write_text("bahar wali file", encoding="utf-8")
        self._saved = (
            config.DATA_DIR, config.DATA_FILE, config.LOG_FILE,
            config.GLOBAL_RULES_FILE, config.MCP_TIMEOUT,
            config.COMPACT_TOKEN_LIMIT, config.COMPACT_KEEP_MESSAGES,
            config.RULES_LIMIT,
        )
        config.DATA_DIR = self.temp / "data"
        config.DATA_DIR.mkdir()
        config.DATA_FILE = config.DATA_DIR / "wave_data.json"
        config.LOG_FILE = config.DATA_DIR / "actions.log"
        config.GLOBAL_RULES_FILE = self.temp / "WAVE_RULES.md"
        coder.reset(self.ws)
        mcp.close_all()

    def tearDown(self):
        (config.DATA_DIR, config.DATA_FILE, config.LOG_FILE,
         config.GLOBAL_RULES_FILE, config.MCP_TIMEOUT,
         config.COMPACT_TOKEN_LIMIT, config.COMPACT_KEEP_MESSAGES,
         config.RULES_LIMIT) = self._saved
        coder.reset()
        mcp.close_all()
        shutil.rmtree(self.temp, ignore_errors=True)

    def write(self, relative, text):
        path = self.ws / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def act(self, approve=True):
        coder.set_mode("act")
        coder.set_approver(lambda _proposal: approve)

    def edit(self, path, old, new):
        return coder.dispatch(
            "edit_file", {"path": path, "old": old, "new": new})


class FakeProvider:
    def __init__(self, reply="Theek hai, UD sir."):
        self.reply = reply
        self.seen = []

    def chat_step(self, messages, tools):
        self.seen.append(messages)
        return ToolTurn("text", text=self.reply)


def make_bot(provider, specs=None):
    bot = object.__new__(agent.Agent)
    bot.provider = provider
    bot.model = "fake-model"
    bot.provider_name = "fake"
    bot.tool_specs = specs or agent.ALL_TOOL_SPECS
    return bot


# ============================================================ 1. Checkpoints
@unittest.skipUnless(HAS_GIT, "git is needed for checkpoints")
class CheckpointTests(Base):
    def test_snapshot_undo_last_step_and_all(self):
        self.write("a.txt", "v1\n")
        self.act()
        self.assertIn("OK", self.edit("a.txt", "v1", "v2"))
        self.assertEqual((self.ws / "a.txt").read_text(), "v2\n")
        self.assertIn("OK", self.edit("a.txt", "v2", "v3"))
        self.assertEqual((self.ws / "a.txt").read_text(), "v3\n")
        records = checkpoints.list_records(self.ws)
        self.assertEqual([r["id"] for r in records], ["cp002", "cp001"])
        self.assertEqual(records[0]["files"], 1)
        self.assertIn("cp001", checkpoints.describe(records[1]))
        self.assertTrue((self.ws / checkpoints.SHADOW_DIR_NAME).is_dir())
        self.assertFalse((self.ws / ".git").exists())

        with redirect_stdout(io.StringIO()):
            result = checkpoints.undo(self.ws, 1)
        self.assertEqual(result["undone"], 1)
        self.assertEqual((self.ws / "a.txt").read_text(), "v2\n")
        self.assertEqual(len(checkpoints.list_records(self.ws)), 1)

        with redirect_stdout(io.StringIO()):
            result = checkpoints.undo(self.ws, 1)
        self.assertEqual((self.ws / "a.txt").read_text(), "v1\n")
        self.assertEqual(checkpoints.list_records(self.ws), [])

    def test_undo_removes_new_file(self):
        self.act()
        result = coder.dispatch(
            "write_file", {"path": "new.txt", "content": "hello\n"})
        self.assertIn("OK", result)
        self.assertTrue((self.ws / "new.txt").exists())
        with redirect_stdout(io.StringIO()):
            checkpoints.undo(self.ws, 1)
        self.assertFalse((self.ws / "new.txt").exists())

    def test_undo_multiple_steps_keeps_earlier_change(self):
        self.write("a.txt", "v1\n")
        self.act()
        self.edit("a.txt", "v1", "v2")
        self.edit("a.txt", "v2", "v3")
        self.edit("a.txt", "v3", "v4")
        self.assertEqual(len(checkpoints.list_records(self.ws)), 3)
        with redirect_stdout(io.StringIO()):
            result = checkpoints.undo(self.ws, 2)
        self.assertEqual(result["undone"], 2)
        self.assertEqual(result["remaining"], 1)
        self.assertEqual((self.ws / "a.txt").read_text(), "v2\n")

    def test_undo_more_than_available_and_empty(self):
        with self.assertRaises(checkpoints.CheckpointError):
            checkpoints.undo(self.ws, 1)
        self.write("a.txt", "v1\n")
        self.act()
        self.edit("a.txt", "v1", "v2")
        with self.assertRaises(checkpoints.CheckpointError) as caught:
            checkpoints.undo(self.ws, 5)
        self.assertIn("5", str(caught.exception))
        self.assertIn("fix", caught.exception.__dict__)

    def test_restore_by_id_and_clear(self):
        self.write("a.txt", "v1\n")
        self.act()
        self.edit("a.txt", "v1", "v2")
        self.edit("a.txt", "v2", "v3")
        self.edit("a.txt", "v3", "v4")
        first = [r for r in checkpoints.list_records(self.ws)
                 if r["id"] == "cp001"][0]
        with redirect_stdout(io.StringIO()):
            result = checkpoints.restore(self.ws, "cp001")
        self.assertEqual(result["checkpoint"], "cp001")
        self.assertEqual((self.ws / "a.txt").read_text(), "v1\n")
        self.assertEqual(first["label"], "edit a.txt")
        with self.assertRaises(checkpoints.CheckpointError):
            checkpoints.restore(self.ws, "cp999")

        result = checkpoints.clear(self.ws)
        self.assertEqual(result["removed"], 3)
        self.assertFalse((self.ws / checkpoints.SHADOW_DIR_NAME).exists())
        self.assertEqual((self.ws / "a.txt").read_text(), "v1\n")
        self.assertEqual(checkpoints.list_records(self.ws), [])

    def test_snapshot_failure_warns_but_edit_still_happens(self):
        self.write("a.txt", "old\n")
        self.act()
        out = io.StringIO()
        with mock.patch.object(
                checkpoints, "snapshot", side_effect=RuntimeError("boom")), \
                redirect_stdout(out):
            result = self.edit("a.txt", "old", "new")
        self.assertIn("OK", result)
        self.assertEqual((self.ws / "a.txt").read_text(), "new\n")
        self.assertIn("Warning: checkpoint nahi bana", out.getvalue())
        self.assertIn("Kaam jaari rahega", out.getvalue())

    def test_snapshot_without_git_returns_none_with_warning(self):
        self.write("a.txt", "old\n")
        out = io.StringIO()
        with mock.patch("wave.checkpoints.shutil.which", return_value=None), \
                redirect_stdout(out):
            record = checkpoints.snapshot(self.ws, "edit")
        self.assertIsNone(record)
        self.assertIn("Warning", out.getvalue())
        self.assertIn("Kaam jaari rahega", out.getvalue())

    def test_coder_blocks_checkpoint_folder(self):
        self.act()
        result = coder.dispatch(
            "read_file",
            {"path": checkpoints.SHADOW_DIR_NAME + "/wave_checkpoints.json"})
        self.assertIn("Error:", result)
        self.assertIn("private file", result)

    def test_cli_checkpoints_undo_restore_clear(self):
        from wave import cli
        self.write("a.txt", "v1\n")
        self.act()
        self.edit("a.txt", "v1", "v2")
        self.edit("a.txt", "v2", "v3")
        data = store.default_data()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("checkpoints", data)
        self.assertEqual(code, 0)
        self.assertIn("cp002", out.getvalue())
        self.assertIn("cp001", out.getvalue())
        self.assertIn("files", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("undo 1", data)
        self.assertEqual(code, 0)
        self.assertEqual((self.ws / "a.txt").read_text(), "v2\n")
        self.assertIn("Undo ho gaya", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("checkpoint restore cp001", data)
        self.assertEqual(code, 0)
        self.assertEqual((self.ws / "a.txt").read_text(), "v1\n")
        self.assertIn("Restore ho gaya", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("checkpoint clear", data)
        self.assertEqual(code, 0)
        self.assertIn("clear", out.getvalue().lower())
        self.assertEqual(checkpoints.list_records(self.ws), [])

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("undo", data)
        self.assertEqual(code, 1)
        self.assertIn("koi checkpoint nahi", out.getvalue().lower())

    def test_gui_checkpoint_panel_logic(self):
        self.write("a.txt", "v1\n")
        self.act()
        self.edit("a.txt", "v1", "v2")
        panel = gui_core.CheckpointPanel()
        items = panel.items()
        self.assertEqual(len(items), 1)
        line = panel.format_item(items[0])
        self.assertIn("cp001", line)
        self.assertIn("1 files", line)
        self.assertIn("edit a.txt", line)
        panel.restore("cp001")
        self.assertEqual((self.ws / "a.txt").read_text(), "v1\n")


# ================================================================ 2. Rules
class RulesTests(Base):
    def test_load_workspace_and_global_rules(self):
        config.GLOBAL_RULES_FILE.write_text("Global rule: short lines.\n",
                                            encoding="utf-8")
        self.write("WAVE.md", "# Project\nUse Python stdlib.\n")
        self.write("AGENTS.md", "Run tests before push.\n")
        info = rules.load(self.ws)
        labels = [s["label"] for s in info["sources"]]
        self.assertEqual(labels, ["global", "WAVE.md", "AGENTS.md"])
        self.assertIn("Global rule: short lines.", info["text"])
        self.assertIn("Use Python stdlib.", info["text"])
        self.assertIn("Run tests before push.", info["text"])
        self.assertLessEqual(info["chars"], config.RULES_LIMIT)
        self.assertEqual(info["warnings"], [])
        self.assertEqual(info["sources"][1]["lines"], 2)
        self.assertTrue(all(not s["trimmed"] for s in info["sources"]))

        block = rules.prompt_block(self.ws)
        self.assertIn("Workspace rules", block)
        self.assertIn("Use Python stdlib.", block)
        self.assertIn("never override Plan mode", block)

    def test_rules_trim_with_warning(self):
        self.write("WAVE.md", "W" * 3000)
        self.write("AGENTS.md", "A" * 3000)
        info = rules.load(self.ws)
        self.assertLessEqual(info["chars"], config.RULES_LIMIT)
        self.assertTrue(info["warnings"])
        self.assertIn("trim", " ".join(info["warnings"]))
        agents = [s for s in info["sources"] if s["label"] == "AGENTS.md"][0]
        self.assertTrue(agents["trimmed"])
        block = rules.prompt_block(self.ws)
        self.assertIn("Rule notes:", block)
        self.assertIn("trim hui", block)

    def test_no_rules(self):
        info = rules.load(self.ws)
        self.assertEqual(info["text"], "")
        self.assertEqual(info["sources"], [])
        self.assertEqual(rules.prompt_block(self.ws), "")
        report = rules.report(self.ws)
        self.assertIn("Koi rules file nahi mili", report)
        self.assertIn("WAVE.md", report)

    def test_rules_cli_and_gui_route(self):
        from wave import cli
        self.write("AGENTS.md", "Always write a test.\n")
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("rules", store.default_data())
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("AGENTS.md", text)
        self.assertIn("Always write a test.", text)
        self.assertIn("1 lines", text)
        self.assertEqual(gui_core.route("/rules"), ("command", "rules"))

    def test_agent_prompt_includes_rules(self):
        self.write("WAVE.md", "Use 4 spaces, never tabs.\n")
        coder.reset(self.ws)
        provider = FakeProvider()
        bot = make_bot(provider)
        bot.run("kya rule hai?")
        messages = provider.seen[0]
        system_text = "\n".join(m.get("content", "") for m in messages
                                if m.get("role") == "system")
        self.assertIn("Workspace rules", system_text)
        self.assertIn("Use 4 spaces, never tabs.", system_text)


# ============================================================= 3. @mentions
class MentionTests(Base):
    def test_extract_tokens(self):
        self.assertEqual(
            mentions.extract("fix @a.py and @docs/, ignore a@b.com"),
            ["a.py", "docs/"])
        self.assertEqual(mentions.extract("no mention here"), [])
        self.assertEqual(mentions.extract("@x.txt, @x.txt"), ["x.txt"])

    def test_file_mention_in_context(self):
        self.write("wave/coder.py", "def hello():\n    return 'needle'\n")
        result = mentions.prepare("ise samjho @wave/coder.py")
        self.assertEqual(result["tokens"], ["wave/coder.py"])
        self.assertIn("@wave/coder.py (file)", result["context"])
        self.assertIn("needle", result["context"])
        self.assertEqual(result["notes"], [])

    def test_folder_mention_gives_list(self):
        self.write("docs/readme.txt", "hello")
        self.write("docs/guide.md", "guide")
        result = mentions.prepare("folder dekho @docs/")
        self.assertIn("@docs/ (folder)", result["context"])
        self.assertIn("readme.txt", result["context"])
        self.assertIn("guide.md", result["context"])
        self.assertEqual(result["notes"], [])

    def test_missing_outside_and_private_mentions(self):
        self.write(".env", "TOPSECRET=1\n")
        result = mentions.prepare("ye dekho @nope.txt")
        self.assertIn("Mention path nahi mila", result["notes"][0])
        self.assertIn("workspace:", result["notes"][0])
        self.assertIn("Mention not found", result["context"])

        result = mentions.prepare("bahar @../outside.txt")
        self.assertIn("workspace ke bahar", result["notes"][0])
        self.assertIn("outside workspace", result["context"])
        self.assertNotIn("bahar wali file", result["context"])

        result = mentions.prepare("secret @.env")
        self.assertIn("private file", result["notes"][0])
        self.assertNotIn("TOPSECRET", result["context"])

    def test_agent_adds_mention_context_and_notes(self):
        self.write("note.txt", "inline CONTEXT_WORD here\n")
        coder.reset(self.ws)
        provider = FakeProvider()
        bot = make_bot(provider)
        bot.run("padho @note.txt")
        system_text = "\n".join(m.get("content", "") for m in provider.seen[0]
                                if m.get("role") == "system")
        self.assertIn("@note.txt (file)", system_text)
        self.assertIn("CONTEXT_WORD", system_text)

        provider2 = FakeProvider()
        bot2 = make_bot(provider2)
        out = io.StringIO()
        with redirect_stdout(out):
            bot2.run("dekho @missing.txt")
        self.assertIn("Note: Mention path nahi mila", out.getvalue())

    def test_mention_budget(self):
        self.write("big.txt", "X" * 500)
        result = mentions.prepare("padho @big.txt", budget=100)
        self.assertIn("bada tha", " ".join(result["notes"]))
        self.assertIn("budget", result["context"])
        self.assertNotIn("XXXX", result["context"])


# ============================================================ 4. Auto-compact
class CompactTests(Base):
    def _history(self, turns=12):
        history = []
        for index in range(turns):
            history.append({"role": "user",
                            "content": "sawal {0} ".format(index) * 12})
            history.append({"role": "assistant",
                            "content": "jawab {0} ".format(index) * 12})
        return history

    def test_small_history_unchanged(self):
        history = [{"role": "user", "content": "hi"},
                   {"role": "assistant", "content": "hello"}]
        result = compact.compact_history(history, token_limit=5000)
        self.assertFalse(result["compacted"])
        self.assertEqual(result["history"], history)
        self.assertEqual(result["summary"], "")

    def test_compact_trigger_summary_and_recent(self):
        history = self._history(12)
        before = compact.estimate_messages(history)
        result = compact.compact_history(history, token_limit=120,
                                         keep_recent=4)
        self.assertTrue(result["compacted"])
        self.assertLess(result["after"], result["before"])
        self.assertLess(result["before"], before + 1)
        new_history = result["history"]
        self.assertEqual(new_history[0]["role"], "system")
        self.assertIn("Compacted summary of earlier conversation",
                      new_history[0]["content"])
        self.assertIn(result["summary"], new_history[0]["content"])
        self.assertIn("sawal 0", result["summary"])
        recent_user = [m for m in new_history if m.get("role") == "user"][-1]
        self.assertIn("sawal 11", recent_user["content"])
        old_users = [m for m in new_history if m.get("role") == "user"
                     and "sawal 1 " in m.get("content", "")]
        self.assertEqual(old_users, [])

    def test_maybe_compact_prints_notice_and_saves_memory(self):
        history = self._history(10)
        saved = []
        out = io.StringIO()
        with mock.patch.object(config, "COMPACT_TOKEN_LIMIT", 100), \
                mock.patch.object(config, "COMPACT_KEEP_MESSAGES", 4), \
                mock.patch.object(compact.memory, "safe_add",
                                  side_effect=lambda *a, **k: saved.append((a, k)) or 7), \
                redirect_stdout(out):
            new_history = compact.maybe_compact(history)
        self.assertIn("Context compacted", out.getvalue())
        self.assertIn("Compacted summary", new_history[0]["content"])
        self.assertEqual(len(saved), 1)
        args, kwargs = saved[0]
        self.assertIn("Context compacted", args[0])
        self.assertIn("sawal 0", args[0])
        self.assertEqual(kwargs.get("kind"), "session")
        self.assertEqual(kwargs.get("source"), "compact")

    def test_agent_run_compacts_long_history(self):
        history = self._history(10)
        provider = FakeProvider("Theek hai.")
        bot = make_bot(provider)
        out = io.StringIO()
        with mock.patch.object(config, "COMPACT_TOKEN_LIMIT", 100), \
                mock.patch.object(config, "COMPACT_KEEP_MESSAGES", 4), \
                mock.patch.object(compact.memory, "safe_add", return_value=1), \
                redirect_stdout(out):
            answer, new_history = bot.run("naya sawal", history)
        self.assertEqual(answer, "Theek hai.")
        self.assertIn("Context compacted", out.getvalue())
        system_text = "\n".join(m.get("content", "") for m in provider.seen[0]
                                if m.get("role") == "system")
        self.assertIn("Compacted summary", system_text)
        self.assertIn("sawal 0", system_text)
        user_texts = [m.get("content", "") for m in provider.seen[0]
                      if m.get("role") == "user"]
        self.assertIn("naya sawal", user_texts[-1])
        self.assertEqual(new_history[-1]["role"], "user")


# ==================================================================== 5. MCP
class McpTests(Base):
    def setUp(self):
        super().setUp()
        self.server = self.temp / "fake_mcp.py"
        self.server.write_text(FAKE_SERVER, encoding="utf-8")

    def command_text(self, script=None):
        return "{0} {1}".format(
            shlex.quote(sys.executable),
            shlex.quote(str(script or self.server)))

    def add_fake(self, name="fake"):
        return mcp.add_server(name, self.command_text())

    def test_config_add_save_list_remove(self):
        name, command = self.add_fake()
        self.assertEqual(name, "fake")
        self.assertIn("fake_mcp.py", " ".join(command))
        saved = json.loads(mcp.config_path().read_text(encoding="utf-8"))
        self.assertIn("fake", saved["servers"])
        with self.assertRaises(mcp.McpError):
            mcp.add_server("bad name!", "python x.py")
        with self.assertRaises(mcp.McpError):
            mcp.add_server("empty", "   ")
        mcp.remove_server("fake")
        self.assertNotIn("fake", mcp.load_config()["servers"])
        with self.assertRaises(mcp.McpError):
            mcp.remove_server("fake")

    def test_client_handshake_list_and_call(self):
        self.add_fake()
        client = mcp.McpClient([sys.executable, str(self.server)],
                               timeout=5, cwd=str(self.ws))
        try:
            client.start()
            tools = client.list_tools()
            names = [tool["name"] for tool in tools]
            self.assertEqual(names, ["echo", "write_note"])
            self.assertEqual(client.call_tool("echo", {"text": "hi"}),
                             "echo: hi")
            written = client.call_tool(
                "write_note", {"path": "made.txt", "text": "likha"})
            self.assertIn("saved", written)
            self.assertEqual((self.ws / "made.txt").read_text(), "likha")
        finally:
            client.close()

    def test_tool_specs_names_and_agent_list(self):
        self.add_fake()
        specs = mcp.tool_specs()
        names = [spec["function"]["name"] for spec in specs]
        self.assertIn("mcp_fake_echo", names)
        self.assertIn("mcp_fake_write_note", names)
        echo_spec = [s for s in specs
                     if s["function"]["name"] == "mcp_fake_echo"][0]
        self.assertEqual(echo_spec["type"], "function")
        self.assertIn("properties", echo_spec["function"]["parameters"])

        provider = FakeProvider()
        with mock.patch.object(agent.providers, "create",
                               return_value=provider):
            bot = agent.Agent("ollama", "llama3.2", "ollama")
        bot_names = [spec["function"]["name"] for spec in bot.tool_specs]
        self.assertIn("mcp_fake_echo", bot_names)
        self.assertIn("edit_file", bot_names)
        self.assertEqual(len(bot_names), len(set(bot_names)))

    def test_plan_mode_blocks_mutating_mcp_allows_readonly(self):
        self.add_fake()
        self.assertTrue(coder.is_plan())
        result = agent.run_tool("mcp_fake_echo", {"text": "hi"}, "req")
        self.assertEqual(result, "echo: hi")
        result = agent.run_tool(
            "mcp_fake_write_note", {"path": "note.txt", "text": "x"}, "req")
        self.assertIn("Plan mode", result)
        self.assertFalse((self.ws / "note.txt").exists())

    def test_act_mode_runs_mcp_tool_and_safety_rules(self):
        self.add_fake()
        coder.set_mode("act")
        result = agent.run_tool(
            "mcp_fake_write_note", {"path": "note.txt", "text": "hello"}, "req")
        self.assertIn("saved", result)
        self.assertEqual((self.ws / "note.txt").read_text(), "hello")

        result = agent.run_tool(
            "mcp_fake_write_note",
            {"path": "../outside.txt", "text": "bad"}, "req")
        self.assertIn("Refused", result)
        self.assertIn("workspace ke bahar", result)
        self.assertEqual(self.outside.read_text(), "bahar wali file")

        result = agent.run_tool(
            "mcp_fake_write_note", {"path": "vault.json", "text": "bad"}, "req")
        self.assertIn("Refused", result)
        self.assertIn("private file", result)
        self.assertFalse((self.ws / "vault.json").exists())

        result = agent.run_tool(
            "mcp_fake_write_note",
            {"path": "note.txt", "text": "please shutdown now"}, "req")
        self.assertIn("Refused", result)
        self.assertIn("band hai", result)

    def test_bad_server_warns_and_wave_keeps_running(self):
        data = mcp.load_config()
        data["servers"]["broken"] = {
            "command": [sys.executable, "-c",
                        "import sys; print('kaboom', file=sys.stderr); sys.exit(1)"],
            "enabled": True,
        }
        mcp.save_config(data)
        self.add_fake()
        out = io.StringIO()
        with redirect_stdout(out):
            specs = mcp.tool_specs()
        names = [spec["function"]["name"] for spec in specs]
        self.assertIn("mcp_fake_echo", names)
        self.assertIn("Warning", out.getvalue())
        self.assertIn("broken", out.getvalue())
        self.assertIn("aage chal raha", out.getvalue())

    def test_broken_config_warns_and_does_not_crash(self):
        mcp.config_path().write_text("{not json", encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            specs = mcp.tool_specs()
        self.assertEqual(specs, [])
        self.assertIn("Warning", out.getvalue())
        self.assertIn("mcp.json", out.getvalue())

    def test_test_server_ok_and_missing(self):
        self.add_fake()
        tools = mcp.test_server("fake", timeout=5)
        self.assertEqual(len(tools), 2)
        with self.assertRaises(mcp.McpError):
            mcp.test_server("ghost")

    def test_timeout_is_clean(self):
        slow = self.temp / "slow_mcp.py"
        slow.write_text(
            "import time\ntime.sleep(30)\n", encoding="utf-8")
        client = mcp.McpClient([sys.executable, str(slow)], timeout=1,
                               cwd=str(self.ws))
        started = __import__("time").time()
        with self.assertRaises(mcp.McpError) as caught:
            client.start()
        self.assertIn("time out", str(caught.exception))
        self.assertLess(__import__("time").time() - started, 10)
        client.close()

    def test_cli_mcp_add_list_test_remove(self):
        from wave import cli
        data = store.default_data()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("mcp add fake " + self.command_text(), data)
        self.assertEqual(code, 0)
        self.assertIn("MCP server add ho gaya", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("mcp list", data)
        self.assertEqual(code, 0)
        self.assertIn("fake", out.getvalue())
        self.assertIn("enabled", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("mcp test fake", data)
        self.assertEqual(code, 0)
        self.assertIn("MCP server OK", out.getvalue())
        self.assertIn("echo", out.getvalue())
        self.assertIn("write_note", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("mcp remove fake", data)
        self.assertEqual(code, 0)
        self.assertIn("hata diya", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("mcp test ghost", data)
        self.assertEqual(code, 1)
        self.assertIn("nahi mila", out.getvalue())


# ============================================================ 6. Model choice
class ModelChoiceTests(Base):
    def test_defaults_live_in_config_and_cover_all_providers(self):
        self.assertEqual(set(config.PROVIDER_DEFAULT_MODELS),
                         set(providers.names()))
        for name in providers.names():
            self.assertEqual(tuple(providers.defaults(name)),
                             tuple(config.PROVIDER_DEFAULT_MODELS[name]))
        self.assertIn("ollama", providers.names())
        self.assertIn("gemini-2.0-flash", providers.defaults("gemini"))

    def test_cli_model_show_provider_and_name_saved(self):
        from wave import cli
        data = store.default_data()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("model ollama qwen2.5-coder", data)
        self.assertEqual(code, 0)
        self.assertEqual(data["ai"], {"provider": "ollama",
                                      "model": "qwen2.5-coder"})
        saved = store.load()
        self.assertEqual(saved["ai"]["provider"], "ollama")
        self.assertEqual(saved["ai"]["model"], "qwen2.5-coder")
        self.assertIn("Model set: ollama / qwen2.5-coder", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("model", data)
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("Provider: ollama", text)
        self.assertIn("Model: qwen2.5-coder", text)
        self.assertIn("Key: nahi chahiye", text)
        self.assertIn("ollama", text)
        self.assertIn("gemini-2.0-flash", text)

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("model gemini", data)
        self.assertEqual(code, 0)
        self.assertEqual(data["ai"], {"provider": "gemini",
                                      "model": "gemini-2.0-flash"})
        self.assertEqual(store.load()["ai"]["model"], "gemini-2.0-flash")
        self.assertIn("Key abhi nahi hai", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("model nope x", data)
        self.assertEqual(code, 2)
        self.assertIn("provider nahi hai", out.getvalue())

    def test_ollama_endpoint_and_adapter(self):
        instance = Ollama("ollama", "llama3.2")
        self.assertEqual(instance.base_url,
                         "http://localhost:11434/v1/chat/completions")
        self.assertTrue(instance.allow_insecure)
        with mock.patch.dict(os.environ,
                             {"WAVE_OLLAMA_URL": "http://192.168.1.5:11434/v1"}):
            self.assertEqual(instance.base_url,
                             "http://192.168.1.5:11434/v1/chat/completions")
        with mock.patch.dict(os.environ,
                             {"WAVE_OLLAMA_URL": "http://host:11434/v1/chat/completions"}):
            self.assertEqual(instance.base_url,
                             "http://host:11434/v1/chat/completions")
        payload = instance._payload([{"role": "user", "content": "hi"}], None)
        self.assertEqual(payload["model"], "llama3.2")
        self.assertIn("Authorization", instance._headers())

    def test_ollama_ask_needs_no_key(self):
        from wave import cli
        data = store.default_data()
        data["ai"] = {"provider": "ollama", "model": "llama3.2"}
        provider = FakeProvider("Namaste from local model.")
        out = io.StringIO()
        with mock.patch.object(agent.providers, "create",
                               return_value=provider), \
                redirect_stdout(out):
            code = cli.handle("ask hello", data)
        self.assertEqual(code, 0)
        self.assertIn("Namaste from local model.", out.getvalue())
        self.assertEqual(provider.seen[0][-1]["content"], "hello")

    def test_api_add_ollama_needs_no_key(self):
        from wave import cli
        data = store.default_data()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.handle("api add ollama", data)
        self.assertEqual(code, 0)
        self.assertIn("key nahi chahiye", out.getvalue())
        self.assertEqual(data["ai"]["provider"], "ollama")
        self.assertIn(data["ai"]["model"], providers.defaults("ollama"))

    def test_gui_model_options_and_parse(self):
        data = store.default_data()
        data["ai"] = {"provider": "ollama", "model": "qwen2.5-coder"}
        options = gui_core.model_options(data)
        self.assertEqual(options[0], "ollama / qwen2.5-coder")
        self.assertIn("gemini / gemini-2.0-flash", options)
        self.assertIn("ollama / llama3.2", options)
        self.assertIn("openai / gpt-4o-mini", options)
        self.assertEqual(gui_core.parse_model_option("ollama / llama3.2"),
                         ("ollama", "llama3.2"))
        self.assertEqual(gui_core.parse_model_option("gemini / gemini-2.5-flash"),
                         ("gemini", "gemini-2.5-flash"))
        self.assertIsNone(gui_core.parse_model_option("not a model"))
        self.assertIsNone(gui_core.parse_model_option("nope / x"))
        empty = gui_core.model_options(store.default_data())
        self.assertIn("ollama / llama3.2", empty)

    def test_cli_help_and_gui_routes_for_part_b(self):
        from wave import cli
        out = io.StringIO()
        with redirect_stdout(out):
            cli.handle("help", store.default_data())
        text = out.getvalue()
        for word in ("checkpoints", "undo", "rules", "mcp"):
            self.assertIn(word, text)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertEqual(gui_core.route("/checkpoints"),
                         ("command", "checkpoints"))
        self.assertEqual(gui_core.route("/undo 2"), ("command", "undo 2"))
        self.assertEqual(gui_core.route("/model ollama llama3.2"),
                         ("command", "model ollama llama3.2"))
        self.assertEqual(gui_core.route("/mcp list"),
                         ("command", "mcp list"))
        engine = gui_core.GuiEngine(store.default_data(), "pass1234")
        settings = engine.settings_text()
        for word in ("/rules", "/checkpoints", "/undo", "/model"):
            self.assertIn(word, settings)


if __name__ == "__main__":
    unittest.main()

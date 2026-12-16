"""Tests for Phase 11: local memory storage, hybrid recall, embedders,
CLI commands, agent tools and the GUI panel logic. No display needed."""

import contextlib
import io
import json
import math
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    agent, cli, config, dev, gui_core, memory, pc, store,
)


class MemoryTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-mem-"))
        self._data_dir = config.DATA_DIR
        self._log = config.LOG_FILE
        self._base = config.BASE_DIR
        config.DATA_DIR = self.temp
        config.LOG_FILE = self.temp / "actions.log"

    def tearDown(self):
        config.DATA_DIR = self._data_dir
        config.LOG_FILE = self._log
        config.BASE_DIR = self._base

    def cli_run(self, line):
        data = store.default_data()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.handle(line, data)
        return buffer.getvalue(), code


class StoreTests(MemoryTestCase):
    def test_add_count_get_list_stats(self):
        memory_id = memory.add("Flask chuna kyunki halka hai",
                               kind="project", source="test")
        self.assertGreater(memory_id, 0)
        self.assertEqual(memory.count(), 1)
        item = memory.get(memory_id)
        self.assertEqual(item["text"], "Flask chuna kyunki halka hai")
        self.assertEqual(item["kind"], "project")
        self.assertEqual(item["source"], "test")
        self.assertEqual(len(memory.list_memories()), 1)
        info = memory.stats()
        self.assertEqual(info["count"], 1)
        self.assertEqual(info["kinds"], {"project": 1})
        self.assertGreater(info["size"], 0)
        self.assertTrue(Path(info["db"]).is_file())
        self.assertEqual(info["embedder"], "local")

    def test_same_note_is_not_doubled(self):
        first = memory.add("snake game uses canvas", kind="code")
        second = memory.add("snake game uses canvas", kind="code")
        self.assertEqual(first, second)
        self.assertEqual(memory.count(), 1)
        other = memory.add("snake game uses canvas", kind="bug")
        self.assertNotEqual(first, other)
        self.assertEqual(memory.count(), 2)

    def test_empty_note_stops(self):
        with self.assertRaises(memory.MemoryStoreError):
            memory.add("   ")

    def test_unknown_kind_becomes_note(self):
        memory_id = memory.add("random fact", kind="weird")
        self.assertEqual(memory.get(memory_id)["kind"], "note")

    def test_forget_one(self):
        first = memory.add("first note")
        second = memory.add("second note")
        self.assertTrue(memory.forget(first))
        self.assertIsNone(memory.get(first))
        self.assertIsNotNone(memory.get(second))
        self.assertEqual(memory.count(), 1)
        self.assertFalse(memory.forget(first))

    def test_forget_bad_id_stops(self):
        with self.assertRaises(memory.MemoryStoreError):
            memory.forget("abc")

    def test_clear(self):
        memory.add("one")
        memory.add("two")
        self.assertEqual(memory.clear(), 2)
        self.assertEqual(memory.count(), 0)
        self.assertEqual(memory.list_memories(), [])

    def test_export(self):
        memory.add("export me jana hai", kind="preference")
        target = self.temp / "backup" / "mem.json"
        path, total = memory.export(str(target))
        self.assertEqual(total, 1)
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["memories"][0]["text"],
                         "export me jana hai")

    def test_list_limit_newest_first(self):
        first = memory.add("one")
        second = memory.add("two")
        third = memory.add("three")
        listed = memory.list_memories(2)
        self.assertEqual([item["id"] for item in listed], [third, second])
        self.assertNotIn(first, [item["id"] for item in listed])

    def test_old_data_files_are_not_touched(self):
        data_file = self.temp / "wave_data.json"
        data_file.write_text('{"user": {}}', encoding="utf-8")
        memory.add("note")
        self.assertEqual(data_file.read_text(encoding="utf-8"),
                         '{"user": {}}')


class SearchTests(MemoryTestCase):
    def test_keyword_search(self):
        flask_id = memory.add("Flask routing project decision", kind="project")
        memory.add("snake canvas game score", kind="project")
        results = memory.search("flask")
        self.assertTrue(results)
        self.assertEqual(results[0]["id"], flask_id)

    def test_like_fallback_without_fts(self):
        target = memory.add("Flask routing project decision", kind="project")
        with mock.patch.object(memory, "_fts_present", return_value=False):
            results = memory.search("flask")
        self.assertTrue(results)
        self.assertEqual(results[0]["id"], target)
        with mock.patch.object(memory, "_fts_present", return_value=False):
            info = memory.stats()
        self.assertFalse(info["fts"])

    def test_hybrid_fuses_keyword_and_vector(self):
        memory.add("Flask routing project decision", kind="project")
        results = memory.search("flask routing")
        self.assertTrue(results)
        via = results[0]["via"]
        self.assertIn("keyword", via)
        self.assertIn("vector", via)
        self.assertGreater(results[0]["score"], 0)

    def test_rrf_puts_shared_item_first(self):
        keyword = [
            {"id": 1, "kind": "note", "text": "a"},
            {"id": 2, "kind": "note", "text": "b"},
        ]
        vector = [
            {"id": 2, "kind": "note", "text": "b"},
            {"id": 3, "kind": "note", "text": "c"},
        ]
        fused = memory.fuse_rrf(keyword, vector, limit=5)
        self.assertEqual(fused[0]["id"], 2)
        self.assertEqual(fused[0]["via"], "keyword,vector")
        self.assertEqual(len(fused), 3)

    def test_empty_query_gives_nothing(self):
        memory.add("something")
        self.assertEqual(memory.search("   "), [])

    def test_context_respects_budget(self):
        for index in range(6):
            memory.add("python code fact number {0} with extra words".format(
                index), kind="code")
        context = memory.context_for("python code fact", budget_chars=120)
        self.assertTrue(context.startswith("Relevant local memory"))
        self.assertLessEqual(len(context), 120)

    def test_context_empty_when_nothing_matches(self):
        self.assertEqual(memory.context_for("zzzznothing"), "")

    def test_record_session(self):
        memory.record_session(3, "version")
        items = memory.list_memories()
        self.assertEqual(items[0]["kind"], "session")
        self.assertIn("3 command(s)", items[0]["text"])
        self.assertIn("version", items[0]["text"])
        self.assertIsNone(memory.record_session(0, ""))


class EmbedderTests(MemoryTestCase):
    def test_local_embedder_is_normalised_and_stable(self):
        embedder = memory.LocalEmbedder()
        first = embedder.embed("Flask routing project")
        second = embedder.embed("Flask routing project")
        other = embedder.embed("snake canvas game")
        self.assertEqual(len(first), memory.LOCAL_DIM)
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        norm = math.sqrt(sum(value * value for value in first))
        self.assertAlmostEqual(norm, 1.0, places=5)
        self.assertEqual(embedder.embed(""), [0.0] * memory.LOCAL_DIM)

    def test_default_embedder_is_local(self):
        self.assertEqual(memory.get_embedder_name(), "local")
        self.assertIsInstance(memory.get_embedder(), memory.LocalEmbedder)

    def test_onnx_unavailable_falls_back_to_local(self):
        conn = memory._connect()
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('embedder', 'onnx')")
        conn.commit()
        conn.close()
        with mock.patch.object(memory.OnnxEmbedder, "available",
                               return_value=False):
            self.assertIsInstance(memory.get_embedder(),
                                  memory.LocalEmbedder)
            with self.assertRaises(memory.MemoryStoreError):
                memory.set_embedder("onnx")

    def test_set_embedder_local_reindexes(self):
        memory.add("Flask routing project decision", kind="project")
        with mock.patch.object(memory.OnnxEmbedder, "available",
                               return_value=False):
            self.assertEqual(memory.set_embedder("local"), "local")
        self.assertEqual(memory.count(), 1)
        self.assertTrue(memory.search("flask"))

    def test_download_needs_runtime(self):
        with mock.patch.object(memory.importlib.util, "find_spec",
                               return_value=None):
            with self.assertRaises(memory.MemoryStoreError):
                memory.download_model()


class CliMemoryTests(MemoryTestCase):
    def test_all_cli_commands(self):
        out, code = self.cli_run("memory add Flask chuna kyunki halka hai")
        self.assertEqual(code, 0)
        self.assertIn("saved", out)

        out, _code = self.cli_run("memory add --kind bug login fix hua")
        self.assertIn("bug", out)

        out, _code = self.cli_run("memory list")
        self.assertIn("Flask chuna", out)
        self.assertIn("login fix", out)

        out, _code = self.cli_run("memory search flask")
        self.assertIn("Flask chuna", out)
        self.assertIn("score", out)

        out, _code = self.cli_run("memory stats")
        self.assertIn("Memories: 2", out)
        self.assertIn("Embedder: local", out)

        export_path = self.temp / "dump.json"
        out, _code = self.cli_run("memory export \"{0}\"".format(export_path))
        self.assertIn("Exported 2", out)
        self.assertTrue(export_path.is_file())

        first_id = memory.list_memories()[-1]["id"]
        out, code = self.cli_run("memory forget {0}".format(first_id))
        self.assertEqual(code, 0)
        self.assertIn("hata di", out)

        out, code = self.cli_run("memory forget 9999")
        self.assertEqual(code, 1)

    def test_memory_clear_needs_yes(self):
        memory.add("one")
        memory.add("two")
        with mock.patch.object(pc, "confirm", return_value=False) as asked:
            out, _code = self.cli_run("memory clear")
        asked.assert_called_once()
        self.assertIn("Cancel", out)
        self.assertEqual(memory.count(), 2)
        with mock.patch.object(pc, "confirm", return_value=True):
            out, _code = self.cli_run("memory clear")
        self.assertIn("Clear ho gaya", out)
        self.assertEqual(memory.count(), 0)

    def test_memory_bad_arguments(self):
        out, code = self.cli_run("memory search")
        self.assertEqual(code, 2)
        self.assertIn("Text do", out)
        out, code = self.cli_run("memory nope")
        self.assertEqual(code, 2)
        self.assertIn("nahi hai", out)

    def test_embedder_status_command(self):
        out, code = self.cli_run("memory embedder status")
        self.assertEqual(code, 0)
        self.assertIn("Embedder setting: local", out)
        self.assertIn("ONNX ready", out)


class AgentMemoryTests(MemoryTestCase):
    def test_memory_tools_are_registered(self):
        names = [
            spec["function"]["name"] for spec in agent.ALL_TOOL_SPECS
        ]
        self.assertIn("memory_save", names)
        self.assertIn("memory_search", names)
        self.assertIn("memory_save", agent.SYSTEM_PROMPT)
        self.assertIn("yaad rakho", agent.SYSTEM_PROMPT)

    def test_save_and_search_tools(self):
        output = memory.dispatch(
            "memory_save",
            {"text": "WAVE GUI uses tkinter", "kind": "code"})
        self.assertIn("OK: memory #", output)
        output = memory.dispatch("memory_search", {"query": "tkinter"})
        self.assertIn("WAVE GUI uses tkinter", output)
        self.assertEqual(memory.count(), 1)

    def test_dev_new_writes_short_note(self):
        config.BASE_DIR = self.temp / "wave-home"
        config.BASE_DIR.mkdir()
        folder = self.temp / "user" / "my-site"
        with mock.patch.object(dev.engine.console, "say",
                               lambda *a, **k: None):
            dev.new("website", str(folder))
        items = memory.list_memories()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "project")
        self.assertIn("Made website", items[0]["text"])
        self.assertIn(str(folder), items[0]["text"])


class GuiMemoryTests(MemoryTestCase):
    def test_route_memory_slash(self):
        self.assertEqual(gui_core.route("/memory stats"),
                         ("command", "memory stats"))

    def test_panel_count_search_delete(self):
        panel = gui_core.MemoryPanel()
        self.assertEqual(panel.count(), 0)
        first = memory.add("Flask routing project decision", kind="project")
        second = memory.add("snake canvas game", kind="project")
        self.assertEqual(panel.count(), 2)
        self.assertEqual(len(panel.items()), 2)
        found = panel.items("flask")
        self.assertTrue(found)
        self.assertEqual(found[0]["id"], first)
        text = panel.format_item(memory.get(second))
        self.assertIn("#{0}".format(second), text)
        self.assertIn("[project]", text)
        self.assertTrue(panel.forget(second))
        self.assertEqual(panel.count(), 1)

    def test_status_shows_real_memory_count(self):
        data = store.default_data()
        self.assertEqual(
            gui_core.status_snapshot(data)["memory"], 0)
        memory.add("one")
        memory.add("two")
        snapshot = gui_core.status_snapshot(data)
        self.assertEqual(snapshot["memory"], 2)
        self.assertIn("MEMORY 2", gui_core.format_status(snapshot))

    def test_gui_engine_runs_memory_command(self):
        engine = gui_core.GuiEngine(store.default_data(), "pass1234")
        events = engine.run_sync("/memory add GUI se yaad rakha")
        replies = [event[1] for event in events if event[0] == "reply"]
        self.assertTrue(any("saved" in text for text in replies), replies)
        events = engine.run_sync("/memory stats")
        replies = [event[1] for event in events if event[0] == "reply"]
        self.assertTrue(any("Memories: 1" in text for text in replies), replies)
        snapshot = gui_core.status_snapshot(store.default_data())
        self.assertEqual(snapshot["memory"], 1)


if __name__ == "__main__":
    unittest.main()

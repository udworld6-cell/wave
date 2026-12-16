"""Tests for Phase 12: App Inspector with small synthetic fixtures.

No real APK/EXE is needed. Samples are built in the temp folder:
- APK with plain XML manifest and one with Android binary XML (AXML)
- Windows PE32 file with one import and strings
- iPhone IPA zip with binary Info.plist
- Website using a fake probe (no network, no browser)
"""

import contextlib
import io
import json
import plistlib
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    agent, cli, config, gui_core, inspector, memory, pc, store,
)

MANIFEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.example.demo" android:versionCode="5"
    android:versionName="1.0.5">
  <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="34" />
  <uses-permission android:name="android.permission.INTERNET" />
  <uses-permission android:name="android.permission.CAMERA" />
  <uses-feature android:name="android.hardware.camera" />
  <application android:label="Demo App" android:name=".DemoApp">
    <activity android:name=".MainActivity" />
    <activity android:name=".SettingsActivity" />
    <service android:name=".SyncService" />
    <uses-library android:name="org.apache.http.legacy" />
  </application>
</manifest>
"""


def make_apk(path, manifest=MANIFEST_XML, extra=None):
    with zipfile.ZipFile(str(path), "w") as zipped:
        zipped.writestr("AndroidManifest.xml", manifest)
        zipped.writestr("classes.dex", b"dex\n035\x00dummy")
        zipped.writestr("classes2.dex", b"dex\n035\x00dummy2")
        zipped.writestr("lib/arm64-v8a/libdemo.so", b"\x7fELFdemo")
        zipped.writestr("assets/config.json", '{"mode": "demo"}')
        zipped.writestr("res/layout/main.xml", "<layout/>")
        zipped.writestr(
            "res/values/strings.xml",
            '<resources><string name="app_name">Demo App</string></resources>')
        zipped.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        for name, data in (extra or {}).items():
            zipped.writestr(name, data)
    return path


def _string_pool(strings):
    utf16 = []
    offsets = []
    data = b""
    for text in strings:
        offsets.append(len(data))
        encoded = text.encode("utf-16le")
        data += struct.pack("<H", len(text)) + encoded + b"\x00\x00"
    header_size = 28
    strings_start = header_size + 4 * len(strings)
    body = b"".join(struct.pack("<I", offset) for offset in offsets) + data
    header = struct.pack(
        "<HHIIIIII", 0x0001, header_size,
        header_size + len(body), len(strings), 0, 0, strings_start, 0)
    return header + body


def _start_element(strings, name, attrs, depth=0):
    ns_idx = 0xFFFFFFFF
    name_idx = strings.index(name)
    attr_ext = struct.pack(
        "<IIHHHHHH", ns_idx, name_idx, 20, 20, len(attrs), 0, 0, 0)
    body = b""
    for attr_name, dtype, value in attrs:
        attr_name_idx = strings.index(attr_name)
        if dtype == 0x03:
            raw = strings.index(value)
            data = raw
        else:
            raw = 0xFFFFFFFF
            data = int(value)
        body += struct.pack(
            "<IIIHBBI", ns_idx, attr_name_idx, raw, 8, 0, dtype, data)
    total = 16 + len(attr_ext) + len(body)
    return struct.pack("<HHIII", 0x0102, 16, total, 1, 0xFFFFFFFF) + \
        attr_ext + body


def _end_element(strings, name):
    name_idx = strings.index(name)
    return struct.pack("<HHIIII", 0x0103, 16, 24, 1, 0xFFFFFFFF, name_idx) + \
        struct.pack("<I", name_idx)


def make_binary_manifest():
    strings = [
        "manifest", "package", "com.bin.demo", "versionCode",
        "versionName", "2.0", "uses-sdk", "minSdkVersion",
        "targetSdkVersion", "uses-permission", "name",
        "android.permission.RECORD_AUDIO", "application", "label",
        "Bin App", "activity", ".HomeActivity",
    ]
    chunks = _string_pool(strings)
    chunks += _start_element(strings, "manifest", [
        ("package", 0x03, "com.bin.demo"),
        ("versionCode", 0x10, 7),
        ("versionName", 0x03, "2.0"),
    ])
    chunks += _start_element(strings, "uses-sdk", [
        ("minSdkVersion", 0x10, 21),
        ("targetSdkVersion", 0x10, 33),
    ], depth=1)
    chunks += _end_element(strings, "uses-sdk")
    chunks += _start_element(strings, "uses-permission", [
        ("name", 0x03, "android.permission.RECORD_AUDIO"),
    ], depth=1)
    chunks += _end_element(strings, "uses-permission")
    chunks += _start_element(strings, "application", [
        ("label", 0x03, "Bin App"),
    ], depth=1)
    chunks += _start_element(strings, "activity", [
        ("name", 0x03, ".HomeActivity"),
    ], depth=2)
    chunks += _end_element(strings, "activity")
    chunks += _end_element(strings, "application")
    chunks += _end_element(strings, "manifest")
    total = 8 + len(chunks)
    return struct.pack("<HHI", 0x0003, 8, total) + chunks


def make_pe(path, extra_ascii=b"", wide_pairs=(), subsystem=2,
            machine=0x14C):
    size = 0x900
    data = bytearray(size)
    data[0:2] = b"MZ"
    pe_off = 0x80
    struct.pack_into("<I", data, 0x3C, pe_off)
    data[pe_off:pe_off + 4] = b"PE\x00\x00"
    opt_off = pe_off + 24
    opt_size = 0xE0
    struct.pack_into("<HHIIIHH", data, pe_off + 4, machine, 1, 1700000000,
                     0, 0, opt_size, 0x102)
    struct.pack_into("<H", data, opt_off, 0x10B)
    struct.pack_into("<I", data, opt_off + 16, 0x1000)
    struct.pack_into("<I", data, opt_off + 56, 0x2000)
    struct.pack_into("<I", data, opt_off + 60, 0x200)
    struct.pack_into("<H", data, opt_off + 68, subsystem)
    struct.pack_into("<I", data, opt_off + 92, 16)
    dd = opt_off + 96
    struct.pack_into("<II", data, dd + 1 * 8, 0x1000, 40)  # import table
    section_off = opt_off + opt_size
    name = b".text\x00\x00\x00"
    data[section_off:section_off + 8] = name
    struct.pack_into("<IIII", data, section_off + 8, 0x400, 0x1000,
                     0x400, 0x200)
    struct.pack_into("<I", data, section_off + 36, 0x60000020)
    raw = 0x200

    def rva_to_raw(rva):
        return raw + (rva - 0x1000)

    # Import descriptor at RVA 0x1000: original thunk 0x1040, name 0x1060.
    struct.pack_into("<IIIII", data, rva_to_raw(0x1000),
                     0x1040, 0, 0, 0x1060, 0x1040)
    struct.pack_into("<II", data, rva_to_raw(0x1040), 0x1080, 0)
    data[rva_to_raw(0x1060):rva_to_raw(0x1060) + 13] = b"KERNEL32.dll\x00"
    struct.pack_into("<H", data, rva_to_raw(0x1080), 0)
    data[rva_to_raw(0x1082):rva_to_raw(0x1082) + 12] = b"CreateFileA\x00"
    data[rva_to_raw(0x1100):rva_to_raw(0x1100) + len(extra_ascii)] = \
        extra_ascii
    wide = "".join(item + "\x00" for item in wide_pairs)
    wide_bytes = wide.encode("utf-16le")
    start = rva_to_raw(0x1400)
    data[start:start + len(wide_bytes)] = wide_bytes
    Path(path).write_bytes(bytes(data))
    return path


def make_ipa(path):
    info = {
        "CFBundleDisplayName": "Demo iOS",
        "CFBundleName": "Demo",
        "CFBundleIdentifier": "com.example.demois",
        "CFBundleShortVersionString": "3.1.0",
        "CFBundleVersion": "42",
        "MinimumOSVersion": "15.0",
        "CFBundleExecutable": "Demo",
        "CFBundleURLTypes": [{"CFBundleURLSchemes": ["demoapp"]}],
    }
    with zipfile.ZipFile(str(path), "w") as zipped:
        zipped.writestr("Payload/Demo.app/Info.plist",
                        plistlib.dumps(info, fmt=plistlib.FMT_BINARY))
        zipped.writestr("Payload/Demo.app/Demo", b"\xcf\xfa\xed\xfe")
        zipped.writestr("Payload/Demo.app/Frameworks/Firebase.framework/Firebase",
                        b"fw")
        zipped.writestr("Payload/Demo.app/PlugIns/Widget.appex/Widget", b"ex")
    return path


class InspectorTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-insp-"))
        self._data_dir = config.DATA_DIR
        self._log = config.LOG_FILE
        self._reports = config.REPORTS_DIR
        self._cache = config.INSPECT_CACHE_DIR
        self._tools = config.EXTRA_TOOLS_DIR
        config.DATA_DIR = self.temp / "data"
        config.DATA_DIR.mkdir()
        config.LOG_FILE = config.DATA_DIR / "actions.log"
        config.REPORTS_DIR = self.temp / "reports"
        config.INSPECT_CACHE_DIR = config.DATA_DIR / "cache" / "inspect"
        config.EXTRA_TOOLS_DIR = self.temp / "tools"

    def tearDown(self):
        config.DATA_DIR = self._data_dir
        config.LOG_FILE = self._log
        config.REPORTS_DIR = self._reports
        config.INSPECT_CACHE_DIR = self._cache
        config.EXTRA_TOOLS_DIR = self._tools

    def cli_run(self, line):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.handle(line, store.default_data())
        return buffer.getvalue(), code


class ApkTests(InspectorTestCase):
    def test_plain_manifest_apk_report(self):
        apk = make_apk(self.temp / "demo.apk")
        report = inspector.analyse_apk(apk)
        self.assertEqual(report["kind"], "android")
        self.assertEqual(report["app_name"], "Demo App")
        details = report["details"]
        self.assertEqual(details["package"], "com.example.demo")
        self.assertEqual(details["version_name"], "1.0.5")
        self.assertEqual(details["version_code"], "5")
        self.assertEqual(details["min_sdk"], "24")
        self.assertEqual(details["target_sdk"], "34")
        self.assertEqual(details["permissions"],
                         ["android.permission.CAMERA",
                          "android.permission.INTERNET"])
        self.assertIn(".MainActivity", details["activities"])
        self.assertIn(".SettingsActivity", details["activities"])
        self.assertEqual(len(report["screens"]), 2)
        self.assertIn("libdemo.so", report["libraries"])
        self.assertIn("org.apache.http.legacy", report["libraries"])
        self.assertIn("assets/config.json", details["assets"])
        self.assertIn("Android SDK", details["framework"])
        self.assertIn("Camera", report["features"])
        self.assertIn("Internet access", report["features"])
        self.assertIn("plan", report)
        self.assertTrue(report["plan"]["files"])
        self.assertTrue(report["plan"]["library"])

    def test_flutter_apk_detected(self):
        apk = make_apk(self.temp / "flutter.apk", extra={
            "lib/arm64-v8a/libflutter.so": b"fl"})
        report = inspector.analyse_apk(apk)
        self.assertEqual(report["details"]["framework"], "Flutter")
        self.assertTrue(any("Flutter" in item for item in report["libraries"]))

    def test_binary_axml_manifest(self):
        binary = make_binary_manifest()
        elements = inspector.parse_binary_xml(binary)
        self.assertTrue(elements)
        facts = inspector._manifest_facts(elements)
        self.assertEqual(facts["package"], "com.bin.demo")
        self.assertEqual(facts["version_name"], "2.0")
        self.assertEqual(facts["version_code"], "7")
        self.assertEqual(facts["min_sdk"], "21")
        self.assertEqual(facts["target_sdk"], "33")
        self.assertEqual(facts["permissions"],
                         ["android.permission.RECORD_AUDIO"])
        self.assertEqual(facts["activities"], [".HomeActivity"])
        self.assertEqual(facts["label"], "Bin App")

        apk = make_apk(self.temp / "binary.apk", manifest=binary)
        report = inspector.analyse_apk(apk)
        self.assertEqual(report["app_name"], "Bin App")
        self.assertEqual(report["details"]["package"], "com.bin.demo")
        self.assertIn("Microphone", report["features"])
        self.assertEqual(report["screens"], [".HomeActivity"])

    def test_broken_apk_and_missing_file(self):
        bad = self.temp / "bad.apk"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(inspector.InspectorError):
            inspector.analyse_apk(bad)
        with self.assertRaises(inspector.InspectorError):
            inspector.analyse_apk(self.temp / "nope.apk")

    def test_deep_without_tools_keeps_base_report(self):
        apk = make_apk(self.temp / "demo.apk")
        with mock.patch.object(inspector, "tool_status",
                               return_value={"jadx": False,
                                             "apktool": False,
                                             "androguard": False}):
            report = inspector.analyse_apk(apk, deep=True)
        self.assertEqual(report["details"]["package"], "com.example.demo")
        self.assertTrue(any("Deep tools missing" in item
                            for item in report["warnings"]))
        self.assertEqual(report["details"]["deep"], {})

    def test_tool_status_missing_and_install_cancel(self):
        apk = make_apk(self.temp / "demo.apk")
        status = inspector.tool_status()
        self.assertEqual(set(status.keys()),
                         {"jadx", "apktool", "androguard"})
        with mock.patch.object(inspector, "_download_file") as download, \
                mock.patch.object(pc, "confirm", return_value=False):
            ok = inspector.install_tool("jadx")
        self.assertFalse(ok)
        download.assert_not_called()
        with self.assertRaises(inspector.InspectorError):
            inspector.install_tool("nope", confirm=lambda _plan: True)


class WindowsTests(InspectorTestCase):
    def test_pe_report(self):
        exe = make_pe(
            self.temp / "demo.exe",
            extra_ascii=b"https://demo.example.com/api\x00",
            wide_pairs=("ProductName", "Demo Tool", "CompanyName", "Demo Co"))
        report = inspector.analyse_pe(exe)
        self.assertEqual(report["kind"], "windows")
        details = report["details"]
        self.assertEqual(details["machine"], "x86 (32-bit)")
        self.assertEqual(details["bits"], "32-bit")
        self.assertEqual(details["subsystem"], "Windows GUI")
        self.assertIn("KERNEL32.dll", details["dlls"])
        self.assertIn("CreateFileA", details["imports"]["KERNEL32.dll"])
        self.assertIn("https://demo.example.com/api", details["urls"])
        self.assertEqual(details["version_info"].get("ProductName"),
                         "Demo Tool")
        self.assertEqual(report["app_name"], "Demo Tool")
        self.assertIn("No digital signature", details["signature"])
        self.assertEqual(report["plan"]["library"], ".NET (WPF/WinForms)"
                         if any(".NET" in f for f in details["frameworks"])
                         else report["plan"]["library"])

    def test_framework_detection(self):
        electron = make_pe(self.temp / "electron.exe",
                           extra_ascii=b"electron.asar\x00")
        report = inspector.analyse_pe(electron)
        self.assertIn("Electron", report["details"]["frameworks"])
        self.assertIn("Electron", report["plan"]["library"])

        python = make_pe(self.temp / "py.exe",
                         extra_ascii=b"PyInstaller\x00PYZ-00.pyz\x00")
        report = inspector.analyse_pe(python)
        self.assertIn("Python (PyInstaller)", report["details"]["frameworks"])

        dotnet = make_pe(self.temp / "net.exe",
                         extra_ascii=b"mscoree.dll\x00")
        report = inspector.analyse_pe(dotnet)
        self.assertIn(".NET (C# ya VB.NET)", report["details"]["frameworks"])

    def test_bad_exe(self):
        junk = self.temp / "junk.exe"
        junk.write_bytes(b"MZ" + b"\x00" * 100)
        with self.assertRaises(inspector.InspectorError):
            inspector.analyse_pe(junk)


class IosTests(InspectorTestCase):
    def test_ipa_basic_structure(self):
        ipa = make_ipa(self.temp / "demo.ipa")
        report = inspector.analyse_ipa(ipa)
        self.assertEqual(report["kind"], "ios")
        self.assertEqual(report["app_name"], "Demo iOS")
        details = report["details"]
        self.assertEqual(details["bundle_id"], "com.example.demois")
        self.assertEqual(details["version"], "3.1.0")
        self.assertEqual(details["build"], "42")
        self.assertEqual(details["min_os"], "15.0")
        self.assertIn("Firebase", details["frameworks"])
        self.assertIn("Widget.appex", details["extensions"])
        self.assertTrue(any("Info.plist" in item
                            for item in details["limits"]))
        self.assertTrue(details["limits"])


class WebsiteTests(InspectorTestCase):
    PAGE = """<html><head><title>Demo Shop</title>
    <meta name="description" content="Demo shop page">
    <script src="https://cdn.example.com/react.production.min.js"></script>
    </head><body>
    <h1>Welcome to Demo Shop</h1>
    <h2>Products</h2>
    <a href="/about">About</a>
    <a href="/pricing">Pricing</a>
    <a href="https://other.example.com/x">Other</a>
    <form><input name="q"></form>
    </body></html>"""

    def fake_probe(self, calls, url):
        data = {
            "url": url, "final_url": url + "/", "title": "Demo Shop",
            "html": self.PAGE,
            "scripts": ["https://cdn.example.com/react.production.min.js"],
            "links": ["/about", "/pricing", "https://other.example.com/x"],
            "screenshots": ["/tmp/shot-desktop.png"],
            "source": "fake",
        }

        def probe(target):
            calls.append(target)
            return data

        return probe

    def test_website_report_and_cache(self):
        calls = []
        result = inspector.analyse_target(
            "https://example.com", probe=self.fake_probe(calls, "https://example.com"))
        report = result["report"]
        self.assertFalse(result["cached"])
        self.assertEqual(report["kind"], "website")
        self.assertIn("React", report["details"]["framework"])
        self.assertEqual(report["screens"][:2],
                         ["Welcome to Demo Shop", "Products"])
        self.assertEqual(report["details"]["routes"],
                         ["/about", "/pricing"])
        self.assertIn("1 form(s)/input", report["features"])
        self.assertEqual(report["details"]["screenshots"],
                         ["/tmp/shot-desktop.png"])
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual(memory.count(), 1)
        self.assertIn("website", memory.list_memories()[0]["text"])

        with mock.patch.object(inspector, "time") as fake_time:
            fake_time.strftime.return_value = "2026-12-15 10:00:00"
            again = inspector.analyse_target(
                "https://example.com", probe=self.fake_probe(calls, ""))
        self.assertTrue(again["cached"])
        self.assertEqual(len(calls), 1)

        fresh = inspector.analyse_target(
            "https://example.com", fresh=True,
            probe=self.fake_probe(calls, "https://example.com"))
        self.assertFalse(fresh["cached"])
        self.assertEqual(len(calls), 2)

    def test_html_parser_and_routes(self):
        parsed = inspector.parse_html(self.PAGE)
        self.assertEqual(parsed["title"], "Demo Shop")
        self.assertEqual(parsed["headings"],
                         ["Welcome to Demo Shop", "Products"])
        self.assertEqual(parsed["forms"], 1)
        routes = inspector._website_routes(
            ["/about", "/style.css", "https://other.example.com/x"],
            "https://example.com/")
        self.assertEqual(routes, ["/about"])

    def test_wordpress_detection(self):
        html = '<link href="/wp-content/themes/x.css"><meta name="generator" content="WordPress 6.0">'
        found = inspector.detect_website_framework(html, [], {})
        self.assertIn("WordPress", found)


class ReportAndSafetyTests(InspectorTestCase):
    def test_report_headings_and_plan(self):
        apk = make_apk(self.temp / "demo.apk")
        result = inspector.analyse_target(apk)
        text = inspector.render_report(result["report"],
                                       cached=result["cached"])
        for heading in ("Ye app kya karti hai", "Screens kaunse hain",
                        "Kaunsi libraries use hui", "Kaise bani",
                        "Kaunse features isme hain",
                        "Isi jaisa feature WAVE me banane ka plan",
                        "Safety"):
            self.assertIn(heading, text)
        self.assertIn("Goal:", text)
        self.assertIn("Library:", text)
        self.assertTrue(Path(result["path"]).is_file())
        json_path = Path(result["path"]).with_suffix(".json")
        saved = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["kind"], "android")
        self.assertEqual(saved["plan"]["library"], result["report"]["plan"]["library"])
        self.assertEqual(memory.count(), 1)

    def test_file_cache_and_fresh(self):
        apk = make_apk(self.temp / "demo.apk")
        first = inspector.analyse_target(apk)
        second = inspector.analyse_target(apk)
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(first["path"], second["path"])
        fresh = inspector.analyse_target(apk, fresh=True)
        self.assertFalse(fresh["cached"])

    def test_safety_banned_requests(self):
        apk = make_apk(self.temp / "demo.apk")
        for request in ("is app ko crack karo", "license bypass plan",
                        "mod apk chahiye"):
            with self.assertRaises(inspector.InspectorError) as caught:
                inspector.analyse_target(apk, request=request)
            self.assertIn("nahi, ud sir", str(caught.exception).lower())

    def test_safety_system_path_and_empty(self):
        with self.assertRaises(inspector.InspectorError):
            inspector.check_request("", "")
        with self.assertRaises(inspector.InspectorError):
            inspector.check_request("/usr/bin/python3", "")
        self.assertEqual(inspector.check_request('"demo.apk"'), "demo.apk")

    def test_unknown_target(self):
        with mock.patch.object(inspector, "check_request",
                               side_effect=inspector.InspectorError("x")):
            with self.assertRaises(inspector.InspectorError):
                inspector.analyse_target("thing.bin")

    def test_latest_report(self):
        self.assertIsNone(inspector.latest_report())
        apk = make_apk(self.temp / "demo.apk")
        inspector.analyse_target(apk)
        latest = inspector.latest_report()
        self.assertEqual(latest["kind"], "android")


class CliGuiTests(InspectorTestCase):
    def test_cli_inspect_apk(self):
        apk = make_apk(self.temp / "demo.apk")
        out, code = self.cli_run('inspect "{0}"'.format(apk))
        self.assertEqual(code, 0)
        self.assertIn("App Inspector Report", out)
        self.assertIn("Demo App", out)
        self.assertIn("Report saved:", out)
        self.assertIn("Memory note saved", out)
        out, _code = self.cli_run('inspect "{0}"'.format(apk))
        self.assertIn("cached", out)
        self.assertIn("Cache se aaya", out)

    def test_cli_help_and_tools(self):
        out, code = self.cli_run("inspect")
        self.assertEqual(code, 0)
        self.assertIn("App Inspector", out)
        self.assertIn("pirated", out)
        self.assertIn("crack", out)
        out, code = self.cli_run("inspect tools")
        self.assertEqual(code, 0)
        self.assertIn("jadx", out)
        self.assertIn("apktool", out)
        self.assertIn("androguard", out)

    def test_cli_bad_target_is_clean(self):
        out, code = self.cli_run("inspect not-a-real-file.exe")
        self.assertEqual(code, 1)
        self.assertIn("File mili nahi", out)

    def test_cli_deep_missing_tools(self):
        apk = make_apk(self.temp / "demo.apk")
        with mock.patch.object(inspector, "tool_status",
                               return_value={"jadx": False,
                                             "apktool": False,
                                             "androguard": False}):
            out, code = self.cli_run('inspect "{0}" --deep'.format(apk))
        self.assertEqual(code, 0)
        self.assertIn("Deep tools missing", out)
        self.assertIn("App Inspector Report", out)

    def test_gui_route_and_panel(self):
        self.assertEqual(
            gui_core.route("/inspect D:/Apps/demo.apk"),
            ("command", "inspect D:/Apps/demo.apk"))
        self.assertEqual(gui_core.route("inspect https://example.com"),
                         ("command", "inspect https://example.com"))
        panel = gui_core.InspectorPanel()
        self.assertIn("No report yet", panel.format(panel.latest()))
        apk = make_apk(self.temp / "demo.apk")
        engine = gui_core.GuiEngine(store.default_data(), "pass1234")
        events = engine.run_sync("inspect {0}".format(apk))
        replies = [item[1] for item in events if item[0] == "reply"]
        self.assertTrue(any("App Inspector Report" in text
                            for text in replies), replies)
        report = panel.latest()
        self.assertIsNotNone(report)
        text = panel.format(report)
        self.assertIn("Demo App", text)
        self.assertIn("Screens:", text)
        self.assertIn("Plan:", text)

    def test_agent_tool(self):
        names = [spec["function"]["name"] for spec in agent.ALL_TOOL_SPECS]
        self.assertIn("app_inspect", names)
        self.assertIn("app_inspect", agent.SYSTEM_PROMPT)
        self.assertIn("pirated", agent.SYSTEM_PROMPT)
        apk = make_apk(self.temp / "demo.apk")
        output = inspector.dispatch("app_inspect", {"target": str(apk)})
        self.assertIn("OK: android report saved", output)
        blocked = inspector.dispatch("app_inspect", {
            "target": str(apk), "request": "crack this app"})
        self.assertIn("Error:", blocked)
        self.assertIn("nahi, ud sir", blocked.lower())


if __name__ == "__main__":
    unittest.main()

"""Tests for Phase 15B: REA-based App Inspector (v1.23.0).

Synthetic samples only: fake magic headers, APK/manifest/DEX, PE, ELF,
Mach-O, JAR, JS/Electron folder, generic folder and a fake website probe.
No real sample is executed and no network call is made.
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

from wave import cli, config, gui_core, inspector, store  # noqa: E402
from wave.third_party.rea import (  # noqa: E402
    evidence as rea_evidence, formats as rea_formats, native as rea_native,
)

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.example.rea" android:versionCode="9"
    android:versionName="1.9.0">
  <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="33" />
  <uses-permission android:name="android.permission.INTERNET" />
  <uses-permission android:name="android.permission.READ_SMS" />
  <uses-permission android:name="android.permission.SEND_SMS" />
  <application android:label="REA Demo">
    <activity android:name=".MainActivity" android:exported="true" />
    <service android:name=".SyncService" />
    <receiver android:name=".BootReceiver" android:exported="true">
      <intent-filter>
        <action android:name="android.intent.action.BOOT_COMPLETED" />
        <category android:name="android.intent.category.DEFAULT" />
      </intent-filter>
    </receiver>
    <provider android:name=".DataProvider"
        android:authorities="com.example.rea.data;com.example.rea.files" />
  </application>
</manifest>
"""


def make_dex():
    strings = ["Lcom/example/Main;", "Ljava/lang/Object;"]
    data = bytearray(0x200)
    data[0:8] = b"dex\n035\x00"
    struct.pack_into("<I", data, 32, len(data))
    struct.pack_into("<I", data, 36, 0x70)
    struct.pack_into("<I", data, 40, 0x12345678)
    struct.pack_into("<II", data, 56, len(strings), 0x70)
    struct.pack_into("<II", data, 64, len(strings), 0x78)
    struct.pack_into("<II", data, 96, 1, 0x80)
    blob = bytearray()
    offsets = []
    for text in strings:
        offsets.append(0x100 + len(blob))
        raw = text.encode("utf-8")
        blob += bytes([len(raw)]) + raw + b"\x00"
    data[0x100:0x100 + len(blob)] = blob
    for index, offset in enumerate(offsets):
        struct.pack_into("<I", data, 0x70 + index * 4, offset)
        struct.pack_into("<I", data, 0x78 + index * 4, index)
    struct.pack_into("<I", data, 0x80, 0)
    return bytes(data)


def make_apk(path, with_dex=True):
    with zipfile.ZipFile(str(path), "w") as zipped:
        zipped.writestr("AndroidManifest.xml", MANIFEST)
        zipped.writestr("classes.dex", make_dex() if with_dex else b"dex\n035\x00bad")
        zipped.writestr("lib/arm64-v8a/libdemo.so", b"\x7fELFdemo")
        zipped.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        zipped.writestr("META-INF/CERT.RSA", b"dummy-cert-payload")
        zipped.writestr("res/layout/main.xml", "<layout/>")
    return path


def make_elf(path):
    data = bytearray(0x400)
    shstr = b"\x00.text\x00.symtab\x00.strtab\x00.shstrtab\x00"
    strtab = b"\x00main\x00"
    data[0x280:0x290] = b"\x90" * 16
    # one ELF64 symbol: main
    struct.pack_into("<IBBHQQ", data, 0x290, 1, 0x12, 0, 1, 0x401000, 16)
    data[0x2C0:0x2C0 + len(strtab)] = strtab
    data[0x2E0:0x2E0 + len(shstr)] = shstr
    ident = b"\x7fELF" + bytes([2, 1, 1]) + b"\x00" * 9
    struct.pack_into("<16sHHIQQQIHHHHHH", data, 0,
                     ident, 2, 62, 1, 0x401000, 0, 0x100, 0,
                     64, 56, 0, 64, 5, 4)
    sh = 0x100
    struct.pack_into("<IIQQQQIIQQ", data, sh + 64,
                     1, 1, 6, 0x401000, 0x280, 0x10, 0, 0, 16, 0)
    struct.pack_into("<IIQQQQIIQQ", data, sh + 128,
                     7, 2, 0, 0, 0x290, 48, 3, 1, 8, 24)
    struct.pack_into("<IIQQQQIIQQ", data, sh + 192,
                     15, 3, 0, 0, 0x2C0, len(strtab), 0, 0, 1, 0)
    struct.pack_into("<IIQQQQIIQQ", data, sh + 256,
                     23, 3, 0, 0, 0x2E0, len(shstr), 0, 0, 1, 0)
    Path(path).write_bytes(bytes(data))
    return path


def make_macho(path):
    data = bytearray(0x400)
    # thin Mach-O 64 little-endian header: magic cf fa ed fe
    struct.pack_into("<IiiIIIII", data, 0, 0xFEEDFACF, 0x0100000C, 0, 2, 2,
                     176, 0, 0)
    pos = 32
    struct.pack_into("<II16sQQQQiiII", data, pos, 0x19, 152, b"__TEXT",
                     0x100000000, 0x1000, 0, 0x400, 7, 5, 1, 0)
    pos += 72
    struct.pack_into("<16s16sQQIIIIIIII", data, pos, b"__text", b"__TEXT",
                     0x100000000, 0x10, 0x300, 4, 0, 0, 0x80000400,
                     0, 0, 0)
    pos += 80
    struct.pack_into("<IIIIII", data, pos, 2, 24, 0x310, 1, 0x320, 8)
    struct.pack_into("<IBBHQ", data, 0x310, 1, 0x0F, 1, 0, 0x100000000)
    data[0x320:0x327] = b"\x00_main\x00"
    Path(path).write_bytes(bytes(data))
    return path


def make_pe(path):
    data = bytearray(0x600)
    data[0:2] = b"MZ"
    pe_off = 0x80
    struct.pack_into("<I", data, 0x3C, pe_off)
    data[pe_off:pe_off + 4] = b"PE\x00\x00"
    opt = pe_off + 24
    opt_size = 0xE0
    struct.pack_into("<HHIIIHH", data, pe_off + 4, 0x14C, 1, 1700000000,
                     0, 0, opt_size, 0x102)
    struct.pack_into("<H", data, opt, 0x10B)
    struct.pack_into("<I", data, opt + 16, 0x1000)
    struct.pack_into("<I", data, opt + 56, 0x2000)
    struct.pack_into("<I", data, opt + 60, 0x200)
    struct.pack_into("<H", data, opt + 68, 2)
    struct.pack_into("<I", data, opt + 92, 16)
    dd = opt + 96
    struct.pack_into("<II", data, dd + 1 * 8, 0x1000, 40)
    sec = opt + opt_size
    data[sec:sec + 8] = b".text\x00\x00\x00"
    struct.pack_into("<IIII", data, sec + 8, 0x400, 0x1000, 0x400, 0x200)
    struct.pack_into("<I", data, sec + 36, 0x60000020)
    raw = 0x200

    def rva(value):
        return raw + (value - 0x1000)

    struct.pack_into("<IIIII", data, rva(0x1000), 0x1040, 0, 0, 0x1060, 0x1040)
    struct.pack_into("<II", data, rva(0x1040), 0x1080, 0)
    data[rva(0x1060):rva(0x1060) + 13] = b"KERNEL32.dll\x00"
    struct.pack_into("<H", data, rva(0x1080), 0)
    data[rva(0x1082):rva(0x1082) + 12] = b"CreateFileA\x00"
    Path(path).write_bytes(bytes(data))
    return path


def make_jar(path):
    with zipfile.ZipFile(str(path), "w") as zipped:
        zipped.writestr("META-INF/MANIFEST.MF",
                        "Manifest-Version: 1.0\nImplementation-Title: DemoJar\n")
        zipped.writestr("com/example/Main.class", b"\xca\xfe\xba\xbe" + b"\x00" * 8)
    return path


def make_dotnet_metadata():
    # Minimal CLR metadata root with #~ and #Strings: Module, TypeDef, Assembly.
    strings = b"\x00MyMod\x00Demo.Asm\x00Demo.Ns\x00DemoClass\x00"
    table = bytearray()
    table += struct.pack("<IBBBBQQ", 0, 2, 0, 0, 0, 0, 0)  # fixed header 24
    valid = (1 << 0) | (1 << 2) | (1 << 32)
    struct.pack_into("<Q", table, 8, valid)
    struct.pack_into("<Q", table, 16, 0)
    table += struct.pack("<III", 1, 1, 1)  # rows: Module, TypeDef, Assembly
    # Module row (10 bytes): Generation(2) Name(2) Guid(2) Guid(2) Guid(2)
    table += struct.pack("<HHHHH", 0, 1, 0, 0, 0)
    # TypeDef row (14 bytes): Flags(4) Name(2) Namespace(2) Extends(2)
    # FieldList(2) MethodList(2)
    table += struct.pack("<IHHHHH", 0x00100001, 24, 16, 0, 1, 1)
    # Assembly row (22 bytes): HashAlg(4) Ver(8) Flags(4) PublicKey(2)
    # Name(2) Culture(2)
    table += struct.pack("<IHHHHIHHH", 0x8004, 1, 2, 3, 4, 0, 0, 7, 0)
    version = b"v4.0.30319\x00\x00"
    header = struct.pack("<IHHII", 0x424A5342, 1, 1, 0, len(version)) + version
    header += struct.pack("<HH", 0, 2)
    names = b"#~\x00\x00" + b"#Strings\x00\x00\x00\x00"
    table_off = len(header) + 2 * 8 + len(names)
    strings_off = table_off + len(table)
    streams = struct.pack("<II", table_off, len(table)) + b"#~\x00\x00"
    streams += struct.pack("<II", strings_off, len(strings))
    streams += b"#Strings\x00\x00\x00\x00"
    return header + streams + bytes(table) + strings


def make_js_folder(folder):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(json.dumps({
        "name": "demo-electron", "version": "2.0.0", "main": "main.js",
        "dependencies": {"electron": "^33.0.0"},
    }), encoding="utf-8")
    (folder / "main.js").write_text(
        "const { app, BrowserWindow, ipcMain } = require('electron');\n"
        "new BrowserWindow({ webPreferences: { nodeIntegration: true, "
        "contextIsolation: false, webSecurity: false } });\n"
        "ipcMain.handle('load-file', async () => 'ok');\n"
        "const api = 'https://api.example.com/v1/data';\n"
        "//# sourceMappingURL=main.js.map\n", encoding="utf-8")
    (folder / "index.html").write_text(
        "<html><body><form method='post' action='/login'>"
        "<input name='user'></form><script src='renderer.js'></script>"
        "<script>window.x=1; //# sourceMappingURL=inline.js.map</script>"
        "</body></html>", encoding="utf-8")
    (folder / "renderer.js").write_text(
        "const { ipcRenderer } = require('electron');\n"
        "ipcRenderer.send('do-thing', 1);\n", encoding="utf-8")
    return folder


def make_fake_probe():
    return {
        "title": "REA Test Site", "final_url": "https://example.com/page",
        "source": "chromium", "screenshots": [],
        "html": (
            "<html><head><title>REA Test Site</title>"
            "<script src='https://cdn.other.example/lib.js'></script></head>"
            "<body><h1>Hello</h1>"
            "<form method='post' action='/submit'>"
            "<input name='email' type='email'></form>"
            "<script>var a=1; //# sourceMappingURL=inline.js.map</script>"
            "</body></html>"),
        "scripts": ["https://example.com/app.js"],
        "links": ["https://example.com/about"],
        "requests": [
            {"url": "https://example.com/app.js", "type": "script"},
            {"url": "https://cdn.other.example/lib.js", "type": "script"},
            {"url": "https://analytics.thirdparty.test/pixel", "type": "img"},
        ],
        "headers": {"content-type": "text/html", "server": "test"},
        "cookies": [
            {"name": "session", "secure": True, "httpOnly": True},
            {"name": "track", "secure": False, "httpOnly": False},
        ],
        "source_maps": [{"url": "https://example.com/app.js.map",
                         "found": True}],
        "source_map_texts": {
            "https://example.com/app.js.map": json.dumps({
                "version": 3, "sources": ["src/app.ts"],
                "sourcesContent": ["const x = 1;"]}),
        },
    }


class Phase15BTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-rea-"))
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

    def assert_evidence_shape(self, report):
        self.assertIsInstance(report["findings"], list)
        self.assertIsInstance(report["limitations"], list)
        for finding in report["findings"]:
            for key in ("id", "title", "risk", "detail", "evidence"):
                self.assertIn(key, finding)
            self.assertTrue(finding["evidence"], finding["id"])
            for item in finding["evidence"]:
                self.assertTrue(item.get("file"), finding["id"])
                self.assertTrue(item.get("detail"), finding["id"])
            self.assertIn(finding["risk"], ("info", "low", "medium", "high"))

    def test_format_detection_magic_bytes_and_types(self):
        elf = self.temp / "fake.elf"
        elf.write_bytes(b"\x7fELF" + b"\x00" * 64)
        macho = self.temp / "fake.macho"
        macho.write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 64)
        pe = self.temp / "fake.exe"
        pe.write_bytes(b"MZ" + b"\x00" * 200)
        generic_zip = self.temp / "plain.zip"
        with zipfile.ZipFile(str(generic_zip), "w") as zipped:
            zipped.writestr("readme.txt", "hello")
        jar = make_jar(self.temp / "demo.jar")
        apk = make_apk(self.temp / "demo.apk")
        ipa = self.temp / "demo.ipa"
        with zipfile.ZipFile(str(ipa), "w") as zipped:
            zipped.writestr("Payload/Demo.app/Info.plist",
                            plistlib.dumps({"CFBundleIdentifier": "x.y"}))
            zipped.writestr("Payload/Demo.app/Demo", b"\xcf\xfa\xed\xfe")
        folder = self.temp / "plain-folder"
        folder.mkdir()
        (folder / "notes.txt").write_text("hi", encoding="utf-8")
        js = make_js_folder(self.temp / "electron-app")
        checks = [
            (elf, "elf", "elf"), (macho, "macho", "macho"),
            (pe, "pe", "windows"), (generic_zip, "zip", "zip"),
            (jar, "jar", "jar"), (apk, "apk", "android"),
            (ipa, "ipa", "ios"), (folder, "folder", "folder"),
            (js, "electron", "javascript"),
            ("https://example.com", "website", "website"),
        ]
        for target, fmt, kind in checks:
            info = rea_formats.detect_target(target)
            self.assertEqual(info["format"], fmt, target)
            self.assertEqual(info["kind"], kind, target)
            self.assertTrue(info["evidence"], target)
        self.assertEqual(inspector.target_kind(apk), "android")
        self.assertEqual(inspector.target_kind(elf), "elf")
        self.assertEqual(inspector.target_kind(js), "javascript")

    def test_apk_manifest_components_dex_evidence_and_limitations(self):
        apk = make_apk(self.temp / "rea-demo.apk")
        report = inspector.analyse_apk(apk)
        self.assertEqual(report["kind"], "android")
        self.assertEqual(report["format"], "apk")
        self.assert_evidence_shape(report)
        details = report["details"]
        self.assertEqual(details["package"], "com.example.rea")
        self.assertEqual(details["target_sdk"], "33")
        components = {item["name"]: item for item in details["components"]}
        main = components["com.example.rea.MainActivity"]
        self.assertTrue(main["exported"])
        self.assertEqual(main["exported_default"], None)
        receiver = components["com.example.rea.BootReceiver"]
        self.assertTrue(receiver["exported"])
        self.assertEqual(receiver["actions"],
                         ["android.intent.action.BOOT_COMPLETED"])
        provider = components["com.example.rea.DataProvider"]
        self.assertEqual(provider["authorities"],
                         ["com.example.rea.data", "com.example.rea.files"])
        self.assertFalse(provider["exported_default"])
        self.assertEqual(details["dex"][0]["classes"],
                         ["Lcom/example/Main;"])
        ids = {item["id"] for item in report["findings"]}
        self.assertIn("apk-exported-com.example.rea.MainActivity", ids)
        self.assertIn("dex-classes.dex", ids)
        self.assertIn("apk-native-libs", ids)
        self.assertIn("apk-signature", ids)
        self.assertTrue(report["limitations"])
        self.assertTrue(any("cryptography" in item or "X.509" in item
                            for item in report["limitations"]))
        md = inspector.render_report(report)
        self.assertIn("## Findings (evidence ke saath)", md)
        self.assertIn("## Limitations", md)
        self.assertIn("Evidence:", md)

    def test_apk_bad_dex_is_graceful_limitation(self):
        apk = make_apk(self.temp / "bad-dex.apk", with_dex=False)
        report = inspector.analyse_apk(apk)
        self.assertTrue(any("DEX" in item for item in report["limitations"]))
        self.assert_evidence_shape(report)

    def test_pe_header_exports_and_evidence(self):
        pe = make_pe(self.temp / "demo.exe")
        report = inspector.analyse_pe(pe)
        self.assertEqual(report["kind"], "windows")
        self.assertEqual(report["format"], "pe")
        self.assertIn("KERNEL32.dll", report["details"]["dlls"])
        self.assert_evidence_shape(report)
        ids = {item["id"] for item in report["findings"]}
        self.assertIn("format-detected", ids)
        self.assertIn("pe-imports", ids)
        self.assertTrue(any("Authenticode" in item
                            for item in report["limitations"]))

    def test_dotnet_metadata_reader(self):
        raw = make_dotnet_metadata()
        info = rea_native._read_dotnet_metadata(raw, 0)
        self.assertTrue(info["present"])
        self.assertEqual(info["assembly"]["name"], "Demo.Asm")
        self.assertEqual(info["assembly"]["version"], "1.2.3.4")
        names = [(item["namespace"], item["name"]) for item in info["typedefs"]]
        self.assertIn(("Demo.Ns", "DemoClass"), names)

    def test_elf_and_macho_static_readers(self):
        elf = make_elf(self.temp / "demo.elf")
        result = inspector.analyse_target(elf)
        report = result["report"]
        self.assertEqual(result["kind"], "elf")
        self.assertEqual(report["kind"], "elf")
        self.assertEqual(report["format"], "elf")
        self.assert_evidence_shape(report)
        details = report["details"]
        self.assertEqual(details["machine"], "x86-64")
        self.assertIn(".text", [item["name"] for item in details["sections"]])
        self.assertIn("main", [item["name"] for item in details["symbols"]])
        macho = make_macho(self.temp / "demo.macho")
        mreport = inspector.analyse_target(macho)["report"]
        self.assertEqual(mreport["kind"], "macho")
        self.assertIn("__text", [item["name"]
                                 for item in mreport["details"]["sections"]])
        self.assertIn("_main", [item["name"]
                                for item in mreport["details"]["symbols"]])
        self.assert_evidence_shape(mreport)

    def test_jar_and_generic_zip(self):
        jar = make_jar(self.temp / "demo.jar")
        report = inspector.analyse_target(jar)["report"]
        self.assertEqual(report["kind"], "jar")
        self.assertEqual(report["details"]["manifest"]
                         .get("Implementation-Title"), "DemoJar")
        self.assertIn("com/example/Main.class", report["details"]["classes"])
        self.assertTrue(any("decompile" in item
                            for item in report["limitations"]))
        self.assert_evidence_shape(report)
        zpath = self.temp / "plain.zip"
        with zipfile.ZipFile(str(zpath), "w") as zipped:
            zipped.writestr("a.txt", "a")
            zipped.writestr("b.bin", "b")
        zreport = inspector.analyse_target(zpath)["report"]
        self.assertEqual(zreport["kind"], "zip")
        self.assert_evidence_shape(zreport)

    def test_js_electron_detection_and_findings(self):
        folder = make_js_folder(self.temp / "electron-app")
        result = inspector.analyse_target(folder)
        report = result["report"]
        self.assertEqual(report["kind"], "javascript")
        self.assertEqual(report["format"], "electron")
        self.assertTrue(report["details"]["electron"])
        self.assertEqual(report["details"]["main"], "main.js")
        self.assertIn("electron", report["details"]["dependencies"])
        self.assertIn("nodeIntegration", report["details"]["flags"])
        self.assertTrue(report["details"]["flags"]["nodeIntegration"]["enabled"])
        self.assertIn("load-file", report["details"]["ipc_channels"])
        self.assertIn("do-thing", report["details"]["ipc_channels"])
        self.assertIn("https://api.example.com/v1/data",
                      report["details"]["urls"])
        self.assertTrue(any(item["url"] == "main.js.map"
                            for item in report["details"]["source_maps"]))
        ids = {item["id"] for item in report["findings"]}
        self.assertIn("js-node-integration", ids)
        self.assertIn("js-context-isolation", ids)
        self.assertIn("js-ipc", ids)
        self.assertIn("malware-warning", ids)
        self.assertTrue(any("sandbox me hi khola, chalaya nahi" in item
                            for item in report["warnings"]))
        self.assert_evidence_shape(report)
        # A plain folder is detected as folder, not JavaScript.
        plain = self.temp / "plain"
        plain.mkdir()
        (plain / "a.txt").write_text("x", encoding="utf-8")
        freport = inspector.analyse_target(plain)["report"]
        self.assertEqual(freport["kind"], "folder")
        self.assert_evidence_shape(freport)

    def test_website_scripts_forms_network_headers_cookies_sourcemap(self):
        report = inspector.analyse_website(
            "https://example.com", probe=lambda _url: make_fake_probe())
        self.assertEqual(report["format"], "website")
        details = report["details"]
        self.assertTrue(any("cdn.other.example" in item["url"]
                            for item in details["network_requests"]))
        self.assertIn("cdn.other.example", details["third_party_domains"])
        self.assertIn("analytics.thirdparty.test",
                      details["third_party_domains"])
        self.assertEqual(details["headers"].get("server"), "test")
        self.assertEqual(len(details["cookies"]), 2)
        self.assertEqual(details["forms_detail"][0]["method"], "post")
        self.assertEqual(details["forms_detail"][0]["action"], "/submit")
        app_map = next(item for item in details["source_maps"]
                       if item["url"] == "https://example.com/app.js.map")
        self.assertIn("src/app.ts", app_map["sources"])
        self.assertEqual(app_map["sources_content"], 1)
        ids = {item["id"] for item in report["findings"]}
        for needed in ("web-network", "web-third-party", "web-headers",
                       "web-cookies", "web-forms", "web-source-maps"):
            self.assertIn(needed, ids)
        self.assert_evidence_shape(report)
        md = inspector.render_report(report)
        self.assertIn("Limitations", md)

    def test_report_json_shape_and_filename(self):
        apk = make_apk(self.temp / "shape.apk")
        result = inspector.analyse_target(apk)
        path = Path(result["path"])
        self.assertEqual(path.parent, config.REPORTS_DIR)
        self.assertRegex(path.name, r"^inspect-.+-\d{8}-\d{6}\.md$")
        json_path = path.with_suffix(".json")
        self.assertTrue(json_path.is_file())
        data = json.loads(json_path.read_text(encoding="utf-8"))
        for key in ("schema", "kind", "format", "target", "app_name",
                    "summary", "details", "findings", "limitations",
                    "warnings", "plan", "safety"):
            self.assertIn(key, data)
        self.assertEqual(data["schema"], 1)
        self.assert_evidence_shape(data)
        self.assertTrue(data["findings"][0]["evidence"])
        latest = inspector.latest_report()
        self.assertEqual(latest["kind"], "android")
        self.assertTrue(latest["_report_path"].endswith(".md"))

    def test_missing_tool_is_graceful_with_limitations(self):
        apk = make_apk(self.temp / "deep.apk")
        with mock.patch.object(inspector, "tool_status",
                               return_value={"jadx": False, "apktool": False,
                                             "androguard": False}):
            out, code = self.cli_run('inspect "{0}" --deep'.format(apk))
        self.assertEqual(code, 0)
        self.assertIn("Deep tools missing", out)
        self.assertIn("## Limitations", out)
        self.assertIn("## Findings", out)

    def test_safety_outside_workspace_private_host_and_subprocess(self):
        outside = Path(tempfile.mkstemp(prefix="wave-outside-", suffix=".apk")[1])
        try:
            with self.assertRaises(inspector.InspectorError) as caught:
                inspector.check_request(str(outside))
            self.assertIn("workspace ke bahar", str(caught.exception))
        finally:
            outside.unlink(missing_ok=True)
        for url in ("http://localhost:8000", "http://127.0.0.1",
                    "http://192.168.1.5", "http://10.0.0.2"):
            with self.assertRaises(inspector.InspectorError):
                inspector.check_request(url)
        # Static readers must not call subprocess.run for the sample.
        apk = make_apk(self.temp / "safe.apk")
        with mock.patch("subprocess.run") as run, \
                mock.patch("subprocess.Popen") as popen:
            inspector.analyse_target(apk)
        run.assert_not_called()
        popen.assert_not_called()

    def test_cli_and_gui_routes(self):
        folder = make_js_folder(self.temp / "cli-electron")
        out, code = self.cli_run('inspect "{0}"'.format(folder))
        self.assertEqual(code, 0)
        self.assertIn("Format: electron", out)
        self.assertIn("Findings", out)
        self.assertIn("Limitations", out)
        self.assertIn("Report saved:", out)
        out, code = self.cli_run("inspect")
        self.assertEqual(code, 0)
        for word in ("ELF", "Mach-O", "JAR", "JS/Electron", "folder",
                     "REA-based", "evidence"):
            self.assertIn(word, out)
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertEqual(gui_core.route("/inspect D:/Apps/demo.apk"),
                         ("command", "inspect D:/Apps/demo.apk"))
        panel = gui_core.InspectorPanel()
        latest = panel.latest()
        self.assertIsNotNone(latest)
        text = panel.format(latest)
        for word in ("Format:", "Findings:", "Limitations:", "Report:"):
            self.assertIn(word, text)
        self.assertRegex(text, r"Report: .*inspect-.*\.md")
        # Live progress: interactive GUI engine streams inspection lines.
        apk = make_apk(self.temp / "stream.apk")
        engine = gui_core.GuiEngine(store.default_data(), "pass1234",
                                    interactive=True)
        self.assertTrue(engine.submit("inspect {0}".format(apk)))
        engine.wait(15)
        events = engine.poll()
        engine.stop()
        streams = [item[1] for item in events if item[0] == "stream"]
        self.assertTrue(any("Inspect: format" in line for line in streams),
                        streams)
        self.assertTrue(any("report saved" in line for line in streams),
                        streams)

    def test_every_finding_requires_evidence(self):
        with self.assertRaises(ValueError):
            rea_evidence.make_finding("x", "No evidence", "info", "bad", [])
        with self.assertRaises(ValueError):
            rea_evidence.make_evidence("file", "detail") and \
                rea_evidence.make_finding(
                    "x", "Bad", "info", "bad",
                    [{"file": "", "detail": ""}])


if __name__ == "__main__":
    unittest.main()

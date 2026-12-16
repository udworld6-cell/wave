"""App Inspector for WAVE (Phase 12).

Looks inside an Android APK, a Windows EXE, an iPhone IPA or a website and
writes one clear report:

- Ye app kya karti hai
- Screens kaunse hain
- Kaunsi libraries use hui
- Kaise bani
- Kaunse features isme hain
- Isi jaisa feature WAVE me banane ka plan

Base analysis uses only the Python standard library (zip/XML/PE parsing).
Heavy tools (jadx, apktool, androguard) are optional and download on demand
into tools/, only after a typed yes.

Safety, in code and in the report:
- inspect only your own app or an app you are allowed to inspect
- no cracking, no license bypass, no password or login breaking
- no pirated apps
"""

import hashlib
import html.parser
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import time
import ipaddress
import socket
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from . import browser, browser_setup, config, console, memory, pc, web
from .third_party.rea import android as rea_android
from .third_party.rea import evidence as rea_evidence
from .third_party.rea import formats as rea_formats
from .third_party.rea import javascript as rea_javascript
from .third_party.rea import native as rea_native
from .third_party.rea import web as rea_web

MAX_LIST = 60
MAX_STRINGS_BYTES = 8 * 1024 * 1024
MAX_APK_ENTRIES = 6000
URL_RE = re.compile(r"https?://[^\s\"'<>)\]}]+")
JAVA_CLASS_RE = re.compile(r"class\s+([A-Za-z_][A-Za-z0-9_]*)")

SAFETY_TEXT = (
    "Sirf apni app ya jis app ko inspect karne ki permission hai, wahi "
    "inspect karo. WAVE crack, license bypass, password/login todna, ya "
    "pirated app par kaam nahi karta."
)
SAFETY_RULES = (
    "Sirf apni app ya allowed app par inspect chalao.",
    "Koi crack, keygen ya license bypass nahi.",
    "Koi password, OTP ya login nahi todna.",
    "Koi pirated app nahi. Report me aisi koi cheez nahi aayegi.",
)
BANNED_PHRASES = (
    "crack", "keygen", "license bypass", "licence bypass", "serial key",
    "pirated", "pirate app", "password tod", "login bypass", "mod apk",
    "paid app free", "bypass license", "bypass login", "hack password",
    "full version free", "unlock paid",
)
SYSTEM_PREFIXES = (
    "c:\\windows", "/system", "/usr/bin", "/bin", "/sbin", "/etc",
    "/usr/sbin", "/library/apple", "/private/var/db",
)

TOOL_INFO = {
    "jadx": {
        "about": "JADX decompiler (Java classes aur code padhne ke liye)",
        "size": "about 40 MB",
        "url": "https://github.com/skylot/jadx/releases/download/"
               "v1.5.1/jadx-1.5.1.zip",
    },
    "apktool": {
        "about": "Apktool (resources aur decoded manifest ke liye)",
        "size": "about 25 MB",
        "url": "https://github.com/iBotPeaches/Apktool/releases/download/"
               "v2.9.3/apktool_2.9.3.jar",
    },
    "androguard": {
        "about": "Androguard (Python APK parser, extra detail)",
        "size": "about 10 MB (pip)",
        "url": "",
    },
}


class InspectorError(Exception):
    """Clean message plus one fix line. Never a traceback."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


_STREAM = None


def set_stream(func):
    """GUI hook: receive short live progress lines during inspection."""
    global _STREAM
    _STREAM = func


def _progress(text):
    if _STREAM is not None:
        try:
            _STREAM("Inspect: " + str(text))
        except Exception:
            pass


def _say(text=""):
    console.say(text)


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _slug(text):
    value = re.sub(r"[^0-9A-Za-z._-]+", "-", str(text or "")).strip("-")
    return value[:48] or "app"


def _human_size(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return ("{0:.1f} {1}".format(size, unit)
                    if unit != "B" else "{0} B".format(size))
        size /= 1024.0
    return "{0} B".format(size)


# --------------------------------------------------------------- safety
def _public_website_host(host):
    """Only public web hosts: no localhost, loopback, private or link-local IPs."""
    host = str(host or "").strip().lower().rstrip(".")
    if not host or host in ("localhost",) or host.endswith(
            (".localhost", ".local", ".internal", ".home", ".lan")):
        return False
    try:
        address = ipaddress.ip_address(host)
        return address.is_global
    except ValueError:
        pass
    try:
        for info in socket.getaddrinfo(host, None):
            address = ipaddress.ip_address(info[4][0])
            if not address.is_global:
                return False
    except OSError:
        # DNS failure is reported by the fetch step; host syntax is public.
        return True
    return True


def _allowed_roots():
    """Workspace roots where sample files may live (WAVE folder/work folder)."""
    roots = []
    for base in (config.BASE_DIR, config.REPORTS_DIR.parent,
                 config.DATA_DIR.parent):
        try:
            roots.append(Path(base).resolve())
        except OSError:
            continue
    try:
        from . import coder
        roots.append(Path(coder.workspace()).resolve())
    except Exception:
        pass
    unique = []
    for item in roots:
        if item not in unique:
            unique.append(item)
    return unique


def check_request(target, request=""):
    """Refuse banned intent, system paths, outside-workspace paths and empty targets."""
    target = str(target or "").strip().strip("'\"")
    if not target:
        raise InspectorError(
            "Path ya URL do, UD sir.",
            fix='inspect "D:/Apps/demo.apk"   ya   inspect https://example.com')
    low_request = (request or "").lower()
    for phrase in BANNED_PHRASES:
        if phrase in low_request:
            raise InspectorError(
                "Nahi, UD sir. WAVE crack, license bypass, password/login "
                "todna, ya pirated app par kaam nahi karta.",
                fix="Sirf apni ya allowed app inspect karo.")
    low_target = target.lower()
    if not low_target.startswith(("http://", "https://")):
        for prefix in SYSTEM_PREFIXES:
            if low_target == prefix or low_target.startswith(prefix + os.sep) \
                    or low_target.startswith(prefix + "/"):
                raise InspectorError(
                    "Ye system folder ka app hai, isliye WAVE ise inspect "
                    "nahi karega: {0}".format(target),
                    fix="Apni app ka path do, jaise D:/Apps/demo.apk")
        path = Path(target).expanduser()
        if path.exists():
            resolved = path.resolve()
            roots = _allowed_roots()
            if not any(resolved == root or root in resolved.parents
                       for root in roots):
                raise InspectorError(
                    "Ye path workspace ke bahar hai, isliye WAVE ise inspect "
                    "nahi karega: {0}".format(target),
                    fix="Sample ko workspace folder ke andar rakho.")
    if low_target.startswith(("http://", "https://")):
        parts = urllib.parse.urlsplit(target)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise InspectorError(
                "Ye URL theek nahi lagta: {0}".format(target),
                fix="inspect https://example.com")
        if not _public_website_host(parts.hostname):
            raise InspectorError(
                "Sirf public website inspect hoti hai; local/private host "
                "allowed nahi: {0}".format(parts.hostname),
                fix="inspect https://example.com")
    return target


def target_kind(target):
    """Return detected kind: android, ios, windows, jar, elf, macho,
    javascript, website, folder or zip (REA magic-byte detection)."""
    try:
        return rea_formats.detect_target(target)["kind"]
    except ValueError:
        raise InspectorError(
            "Ye target samajh nahi aaya: {0}".format(target),
            fix="APK, EXE, IPA, JAR, ELF, Mach-O, JS/Electron, folder "
                "ya http(s) URL do.")


# --------------------------------------------------------- binary Android
def _read_len8(data, pos):
    first = data[pos]
    pos += 1
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[pos], pos + 1
    return first, pos


def _read_len16(data, pos):
    first = struct.unpack_from("<H", data, pos)[0]
    pos += 2
    if first & 0x8000:
        second = struct.unpack_from("<H", data, pos)[0]
        return ((first & 0x7FFF) << 16) | second, pos + 2
    return first, pos


def _read_string_pool(data, offset):
    header_size = struct.unpack_from("<H", data, offset + 2)[0]
    string_count, _style_count, flags, strings_start = struct.unpack_from(
        "<IIII", data, offset + 8)
    if string_count <= 0 or string_count > 200000:
        return []
    utf8 = bool(flags & 0x100)
    offsets = struct.unpack_from(
        "<{0}I".format(string_count), data, offset + header_size)
    strings = []
    for rel in offsets:
        pos = offset + strings_start + rel
        if utf8:
            _utf16_len, pos = _read_len8(data, pos)
            byte_len, pos = _read_len8(data, pos)
            raw = data[pos:pos + byte_len]
            strings.append(raw.decode("utf-8", "replace"))
        else:
            char_len, pos = _read_len16(data, pos)
            raw = data[pos:pos + char_len * 2]
            strings.append(raw.decode("utf-16le", "replace"))
    return strings


def parse_binary_xml(data):
    """Decode Android binary XML (AXML) into a flat element list."""
    if len(data) < 8:
        return None
    chunk_type, header_size, total = struct.unpack_from("<HHI", data, 0)
    if chunk_type != 0x0003:
        return None
    limit = min(len(data), total or len(data))
    strings = []
    elements = []
    stack = []
    pos = header_size
    while pos + 8 <= limit:
        ctype, _cheader, csize = struct.unpack_from("<HHI", data, pos)
        if csize < 8:
            break
        try:
            if ctype == 0x0001:
                strings = _read_string_pool(data, pos)
            elif ctype == 0x0102:
                ns_idx, name_idx = struct.unpack_from("<II", data, pos + 16)
                name = strings[name_idx] if name_idx < len(strings) else ""
                attr_start, attr_size, attr_count = struct.unpack_from(
                    "<HHH", data, pos + 24)
                attrs = {}
                for index in range(attr_count):
                    at = pos + 16 + attr_start + index * attr_size
                    if at + 20 > limit or attr_size < 20:
                        break
                    _ans, aname, raw = struct.unpack_from("<III", data, at)
                    _ts, _res0, dtype, value_int = struct.unpack_from(
                        "<HBBI", data, at + 12)
                    key = strings[aname] if aname < len(strings) else ""
                    if raw != 0xFFFFFFFF and raw < len(strings):
                        value = strings[raw]
                    elif dtype == 0x03 and value_int < len(strings):
                        value = strings[value_int]
                    elif dtype == 0x12:
                        value = "true" if value_int else "false"
                    elif dtype in (0x10, 0x11):
                        if dtype == 0x11 and value_int >= 0x80000000:
                            value_int -= 0x100000000
                        value = str(value_int)
                    else:
                        value = str(value_int)
                    if key:
                        attrs[key] = value
                elements.append({"name": name, "attrs": attrs,
                                 "depth": len(stack)})
                stack.append(name)
            elif ctype == 0x0103:
                if stack:
                    stack.pop()
        except (IndexError, struct.error, ValueError):
            pass
        pos += csize
    return elements


def _local_name(tag):
    return str(tag).rsplit("}", 1)[-1].split(":")[-1]


def parse_manifest_xml(data):
    """Return element list from plain XML or binary AXML manifest."""
    text = data.lstrip()
    if text.startswith(b"<"):
        try:
            root = ET.fromstring(data.decode("utf-8", "replace"))
        except ET.ParseError:
            return None
        elements = []

        def walk(node, depth):
            attrs = {_local_name(key): value
                     for key, value in node.attrib.items()}
            elements.append({"name": _local_name(node.tag),
                             "attrs": attrs, "depth": depth})
            for child in list(node):
                walk(child, depth + 1)

        walk(root, 0)
        return elements
    return parse_binary_xml(data)


def _manifest_facts(elements):
    facts = {
        "package": "", "version_name": "", "version_code": "",
        "min_sdk": "", "target_sdk": "", "permissions": [],
        "activities": [], "services": [], "receivers": [],
        "providers": [], "features": [], "libraries": [],
        "label": "", "application": "",
    }
    for item in elements or []:
        name = item["name"]
        attrs = item["attrs"]
        if name == "manifest":
            facts["package"] = attrs.get("package", facts["package"])
            facts["version_name"] = attrs.get(
                "versionName", facts["version_name"])
            facts["version_code"] = attrs.get(
                "versionCode", facts["version_code"])
        elif name == "uses-sdk":
            facts["min_sdk"] = attrs.get(
                "minSdkVersion", facts["min_sdk"])
            facts["target_sdk"] = attrs.get(
                "targetSdkVersion", facts["target_sdk"])
        elif name == "uses-permission":
            perm = attrs.get("name", "")
            if perm:
                facts["permissions"].append(perm)
        elif name == "uses-feature":
            feature = attrs.get("name", "")
            if feature:
                facts["features"].append(feature)
        elif name == "uses-library":
            lib = attrs.get("name", "")
            if lib:
                facts["libraries"].append(lib)
        elif name == "application":
            facts["application"] = attrs.get("name", "")
            facts["label"] = attrs.get("label", facts["label"])
        elif name == "activity":
            value = attrs.get("name", "")
            if value and value not in facts["activities"]:
                facts["activities"].append(value)
        elif name == "activity-alias":
            value = attrs.get("targetActivity", "") or attrs.get("name", "")
            if value and value not in facts["activities"]:
                facts["activities"].append(value)
        elif name == "service":
            value = attrs.get("name", "")
            if value:
                facts["services"].append(value)
        elif name == "receiver":
            value = attrs.get("name", "")
            if value:
                facts["receivers"].append(value)
        elif name == "provider":
            value = attrs.get("name", "")
            if value:
                facts["providers"].append(value)
    return facts


PERMISSION_FEATURES = {
    "INTERNET": "Internet access",
    "ACCESS_NETWORK_STATE": "Network status",
    "CAMERA": "Camera",
    "RECORD_AUDIO": "Microphone",
    "ACCESS_FINE_LOCATION": "GPS location",
    "ACCESS_COARSE_LOCATION": "Approx location",
    "READ_CONTACTS": "Contacts read",
    "WRITE_CONTACTS": "Contacts write",
    "READ_EXTERNAL_STORAGE": "Storage read",
    "WRITE_EXTERNAL_STORAGE": "Storage write",
    "POST_NOTIFICATIONS": "Notifications",
    "VIBRATE": "Vibration",
    "BLUETOOTH": "Bluetooth",
    "READ_SMS": "SMS read",
    "RECEIVE_SMS": "SMS receive",
    "CALL_PHONE": "Phone calls",
    "READ_PHONE_STATE": "Phone state",
    "WAKE_LOCK": "Keep screen awake",
    "FOREGROUND_SERVICE": "Background service",
}


def _android_framework(names, lower_names):
    if any(name.endswith("libflutter.so") for name in names):
        return "Flutter"
    if any(name.endswith("libreactnativejni.so") or
           name.endswith("libhermes.so") for name in names):
        return "React Native"
    if any(name.endswith("libunity.so") for name in names):
        return "Unity"
    if any(name.endswith("libcordova.so") for name in names) or \
            "assets/www/cordova.js" in lower_names:
        return "Apache Cordova"
    if any(name.endswith(".dex") for name in names):
        return "Android SDK (Java/Kotlin)"
    return "Android APK"


def analyse_apk(path, deep=False):
    path = Path(path)
    if not path.is_file():
        raise InspectorError(
            "APK file mili nahi: {0}".format(path),
            fix="Sahi APK path do.")
    if path.stat().st_size == 0:
        raise InspectorError("APK file khali hai: {0}".format(path))
    try:
        archive = zipfile.ZipFile(str(path))
    except (zipfile.BadZipFile, OSError) as exc:
        raise InspectorError(
            "APK zip file nahi khul rahi: {0}".format(exc),
            fix="Poori APK file chuno, adhoori nahi.")

    warnings = []
    entries = []
    with archive:
        infos = archive.infolist()
        total_entries = len(infos)
        names = [info.filename for info in infos[:MAX_APK_ENTRIES]]
        lower_names = {name.lower() for name in names}
        total_uncompressed = sum(getattr(info, "file_size", 0)
                                 for info in infos)
        for info in infos[:MAX_APK_ENTRIES]:
            entries.append({"name": info.filename,
                            "size": getattr(info, "file_size", 0)})
        manifest_elements = []
        if "AndroidManifest.xml" in names:
            try:
                raw = archive.read("AndroidManifest.xml")[:2 * 1024 * 1024]
                manifest_elements = parse_manifest_xml(raw) or []
            except Exception as exc:
                warnings.append(
                    "AndroidManifest.xml padha nahi ja saka: {0}".format(exc))
        else:
            warnings.append("APK me AndroidManifest.xml nahi mila.")

        dex_files = sorted(name for name in names
                           if re.match(r"classes\d*\.dex$", name))
        native_libs = sorted(name for name in names
                             if name.startswith("lib/") and
                             name.endswith(".so"))
        assets = sorted(name for name in names
                        if name.startswith("assets/") and
                        not name.endswith("/"))
        res_count = sum(1 for name in names if name.startswith("res/"))
        top = {}
        for name in names:
            prefix = name.split("/", 1)[0]
            top[prefix] = top.get(prefix, 0) + 1

        app_name = ""
        if "res/values/strings.xml" in names:
            try:
                text = archive.read("res/values/strings.xml").decode(
                    "utf-8", "replace")
                match = re.search(
                    r'<string[^>]*name="app_name"[^>]*>(.*?)</string>',
                    text, re.S)
                if match:
                    app_name = match.group(1).strip()
            except Exception:
                pass

    facts = _manifest_facts(manifest_elements)
    label = facts["label"]
    if label.startswith("@") or label.startswith("?"):
        label = ""
    app_name = label or app_name or path.stem
    framework = _android_framework(names, lower_names)

    libraries = []
    for lib in facts["libraries"]:
        libraries.append(lib)
    for lib in native_libs:
        base = lib.rsplit("/", 1)[-1]
        if base not in libraries:
            libraries.append(base)
    if dex_files:
        libraries.append("Android framework (dex x{0})".format(len(dex_files)))
    if framework not in ("Android APK", "Android SDK (Java/Kotlin)"):
        libraries.append(framework)

    permissions = sorted(set(facts["permissions"]))
    activities = facts["activities"]
    screens = list(activities) if activities else [
        "(manifest me activity nahi mili)"]

    features = []
    for perm in permissions:
        short = perm.rsplit(".", 1)[-1]
        text = PERMISSION_FEATURES.get(short)
        if text and text not in features:
            features.append(text)
    if activities:
        features.append("{0} screen(s)/activity".format(len(activities)))
    if facts["services"]:
        features.append("{0} background service(s)".format(
            len(facts["services"])))
    if assets:
        features.append("{0} bundled asset(s)".format(len(assets)))
    if not features:
        features = ["Basic Android app"]

    summary = (
        "{0} ek Android app hai (package {1}, version {2}{3}). "
        "Isme {4} screens/activities, {5} permissions aur {6} libraries hain. "
        "Banaya gaya: {7}.".format(
            app_name, facts["package"] or "pata nahi",
            facts["version_name"] or facts["version_code"] or "pata nahi",
            ", code {0}".format(facts["version_code"])
            if facts["version_name"] and facts["version_code"] else "",
            len(activities), len(permissions), len(libraries), framework))

    details = {
        "file": str(path), "size": path.stat().st_size,
        "size_human": _human_size(path.stat().st_size),
        "package": facts["package"], "version_name": facts["version_name"],
        "version_code": facts["version_code"],
        "min_sdk": facts["min_sdk"], "target_sdk": facts["target_sdk"],
        "permissions": permissions, "activities": activities,
        "services": facts["services"], "receivers": facts["receivers"],
        "providers": facts["providers"], "libraries": libraries,
        "native_libraries": native_libs, "assets": assets[:MAX_LIST],
        "dex_files": dex_files, "framework": framework,
        "structure": {
            "entries": total_entries,
            "uncompressed": total_uncompressed,
            "res_files": res_count,
            "top": dict(sorted(top.items(),
                               key=lambda item: -item[1])[:12]),
            "files": [item["name"] for item in entries[:40]],
        },
    }

    report = {
        "schema": 1, "kind": "android", "target": str(path),
        "app_name": app_name, "analysed_at": _now(),
        "summary": summary, "screens": screens, "libraries": libraries,
        "build": "{0}; {1} dex file(s), {2} native library(ies). "
                 "Likely built with Android Studio/Gradle.".format(
                     framework, len(dex_files), len(native_libs)),
        "features": features, "details": details,
        "warnings": warnings,
    }
    if deep:
        _deep_android(path, report)
    report["plan"] = make_plan("android", report)
    report["safety"] = SAFETY_TEXT
    report["format"] = "apk"
    rea_android.enrich(report, path, manifest_elements, names)
    rea_evidence.add_finding(
        report, "format-detected", "Format detected by magic bytes", "info",
        "APK: ZIP local header signature at offset 0; AndroidManifest.xml entry.",
        [rea_evidence.make_evidence(
            str(path), "ZIP signature + manifest entry", offset=0,
            entry="AndroidManifest.xml", snippet="50 4b 03 04")],
        category="format")
    return rea_evidence.finalize_report(report)


# ---------------------------------------------------- on-demand deep tools
def tools_dir():
    return Path(config.EXTRA_TOOLS_DIR)


def tool_paths(name):
    root = tools_dir()
    if name == "jadx":
        return [root / "jadx" / "bin" / "jadx",
                root / "jadx" / "bin" / "jadx.bat",
                root / "jadx" / "bin" / "jadx.exe"]
    if name == "apktool":
        return [root / "apktool" / "apktool.jar",
                root / "apktool" / "apktool.bat",
                root / "apktool" / "apktool"]
    if name == "androguard":
        return [root / "androguard" / "androguard" / "__init__.py"]
    return []


def tool_status():
    status = {}
    for name in TOOL_INFO:
        found = shutil.which(name) is not None
        if not found:
            found = any(path.is_file() for path in tool_paths(name))
        status[name] = found
    return status


def _tool_command(name):
    root = tools_dir()
    if name == "jadx":
        for path in tool_paths("jadx"):
            if path.is_file():
                return [str(path)]
        found = shutil.which("jadx")
        return [found] if found else None
    if name == "apktool":
        jar = root / "apktool" / "apktool.jar"
        if jar.is_file():
            if os.name == "nt":
                bat = root / "apktool" / "apktool.bat"
                if bat.is_file():
                    return [str(bat)]
            return [sys.executable, "-jar", str(jar)]
        found = shutil.which("apktool")
        return [found] if found else None
    if name == "androguard":
        return ["androguard"] if shutil.which("androguard") else None
    return None


def _download_file(url, target):
    """Download one file to target. Replaceable in tests."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "WAVE"})
    with urllib.request.urlopen(request, timeout=120) as response, \
            open(temp, "wb") as handle:
        while True:
            chunk = response.read(1024 * 64)
            if not chunk:
                break
            handle.write(chunk)
    temp.replace(target)


def install_tool(name, confirm=None):
    """Download one deep tool into tools/, only after a typed yes."""
    name = (name or "").strip().lower()
    if name not in TOOL_INFO:
        raise InspectorError(
            "Sirf jadx, apktool ya androguard install hota hai.",
            fix="python -m wave inspect --install jadx")
    info = TOOL_INFO[name]
    confirm = confirm or pc.confirm
    root = tools_dir()
    plan = [
        "{0}: {1}".format(name, info["about"]),
        "Download size: {0}".format(info["size"]),
        "Location: {0}".format(root / name),
        "Internet chahiye. Base WAVE bhaari nahi hoga.",
    ]
    if not confirm(plan):
        _say("Cancel, UD sir. Kuch download nahi hua.")
        return False
    try:
        if name == "jadx":
            target_dir = root / "jadx"
            target_dir.mkdir(parents=True, exist_ok=True)
            archive = root / "jadx.zip"
            _download_file(info["url"], archive)
            with zipfile.ZipFile(str(archive)) as zipped:
                zipped.extractall(str(target_dir))
            try:
                archive.unlink()
            except OSError:
                pass
        elif name == "apktool":
            _download_file(info["url"], root / "apktool" / "apktool.jar")
        elif name == "androguard":
            target_dir = root / "androguard"
            target_dir.mkdir(parents=True, exist_ok=True)
            finished = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--target",
                 str(target_dir), "androguard"],
                capture_output=True, text=True, errors="replace", timeout=300)
            if finished.returncode != 0:
                raise InspectorError(
                    "Androguard install fail hua: {0}".format(
                        (finished.stderr or finished.stdout or "")[-200:]),
                    fix="python -m pip install androguard")
    except InspectorError:
        raise
    except Exception as exc:
        raise InspectorError(
            "{0} download fail hua: {1}".format(name, exc),
            fix="Internet check karo, phir: python -m wave inspect --install {0}".format(name))
    _say("{0} ready hai: {1}".format(name, root / name))
    return True


def _deep_android(path, report):
    status = tool_status()
    details = report["details"]
    details["deep"] = {}
    if not any(status.values()):
        report["warnings"].append(
            "Deep tools missing (jadx, apktool, androguard). Base report "
            "shown. Install: python -m wave inspect --install jadx")
        return
    work = Path(config.INSPECT_CACHE_DIR) / "deep" / _slug(path.stem)
    work.mkdir(parents=True, exist_ok=True)

    if status.get("jadx"):
        command = _tool_command("jadx")
        out = work / "jadx"
        try:
            finished = subprocess.run(
                command + ["-d", str(out), "--no-res", str(path)],
                capture_output=True, text=True, errors="replace",
                timeout=120)
            java_files = list(out.rglob("*.java"))[:400] \
                if out.is_dir() else []
            urls = []
            classes = []
            for item in java_files[:120]:
                try:
                    text = item.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for url in URL_RE.findall(text):
                    if url not in urls and len(urls) < 15:
                        urls.append(url)
                for match in JAVA_CLASS_RE.findall(text):
                    if match not in classes and len(classes) < 20:
                        classes.append(match)
            details["deep"]["jadx"] = {
                "java_files": len(java_files), "urls": urls,
                "classes": classes,
                "exit": getattr(finished, "returncode", None),
            }
            if urls:
                report.setdefault("features", []).append(
                    "Deep scan URLs: " + ", ".join(urls[:3]))
        except (OSError, subprocess.TimeoutExpired) as exc:
            report["warnings"].append("jadx deep scan nahi chala: {0}".format(exc))

    if status.get("apktool"):
        command = _tool_command("apktool")
        out = work / "apktool"
        try:
            subprocess.run(
                command + ["d", "-f", "-o", str(out), str(path)],
                capture_output=True, text=True, errors="replace",
                timeout=120)
            decoded_manifest = out / "AndroidManifest.xml"
            strings_xml = out / "res" / "values" / "strings.xml"
            smali = list(out.rglob("*.smali")) if out.is_dir() else []
            details["deep"]["apktool"] = {
                "decoded_manifest": decoded_manifest.is_file(),
                "strings_xml": strings_xml.is_file(),
                "smali_files": len(smali),
            }
        except (OSError, subprocess.TimeoutExpired) as exc:
            report["warnings"].append(
                "apktool deep scan nahi chala: {0}".format(exc))

    if status.get("androguard"):
        try:
            extra = work / "androguard"
            if extra.is_dir():
                sys.path.insert(0, str(extra))
            from androguard.core.apk import APK  # type: ignore

            apk = APK(str(path))
            details["deep"]["androguard"] = {
                "package": apk.get_package(),
                "version": apk.get_androidversion_name(),
                "permissions": sorted(apk.get_permissions() or [])[:30],
                "activities": apk.get_activities()[:30],
                "files": (apk.get_files() or [])[:30],
            }
        except Exception as exc:
            report["warnings"].append(
                "androguard deep scan nahi chala: {0}".format(exc))


# ------------------------------------------------------------ Windows PE
PE_MACHINES = {
    0x14C: "x86 (32-bit)", 0x8664: "x64 (64-bit)", 0x1C0: "ARM",
    0x1C4: "ARMv7", 0xAA64: "ARM64",
}
PE_SUBSYSTEMS = {
    1: "Native", 2: "Windows GUI", 3: "Windows Console",
    5: "OS/2 Console", 9: "Windows CE GUI", 10: "EFI Application",
    16: "Windows Boot",
}


def _rva_to_offset(rva, sections, size_headers):
    if rva < size_headers:
        return rva
    for section in sections:
        start = section["virtual_address"]
        span = max(section["virtual_size"], section["raw_size"])
        if start <= rva < start + span:
            return section["raw_pointer"] + (rva - start)
    return None


def _read_c_string(handle, offset, limit=260):
    handle.seek(offset)
    data = handle.read(limit)
    end = data.find(b"\x00")
    if end >= 0:
        data = data[:end]
    return data.decode("utf-8", "replace").strip()


def _extract_strings(data, min_len=5):
    ascii_strings = []
    for match in re.finditer(rb"[\x20-\x7e]{%d,}" % min_len, data):
        text = match.group(0).decode("ascii", "replace").strip()
        if text and text not in ascii_strings:
            ascii_strings.append(text)
        if len(ascii_strings) >= 400:
            break
    wide = data.decode("utf-16le", "ignore")
    wide_strings = []
    for match in re.finditer(r"[\x20-\x7e]{%d,}" % min_len, wide):
        text = match.group(0).strip()
        if text and text not in wide_strings:
            wide_strings.append(text)
        if len(wide_strings) >= 400:
            break
    return ascii_strings, wide_strings


def parse_pe(path):
    """Read PE header, sections, imports and signature info with stdlib."""
    path = Path(path)
    file_size = path.stat().st_size
    if file_size < 64:
        raise InspectorError("EXE file bahut chhoti hai: {0}".format(path))
    with open(path, "rb") as handle:
        head = handle.read(64)
        if head[:2] != b"MZ":
            raise InspectorError(
                "Ye Windows EXE/DLL nahi lagti (MZ header nahi mila).",
                fix="Sahi .exe ya .dll file do.")
        pe_offset = struct.unpack_from("<I", head, 0x3C)[0]
        handle.seek(pe_offset)
        if handle.read(4) != b"PE\x00\x00":
            raise InspectorError(
                "PE header nahi mila: {0}".format(path),
                fix="Sahi Windows EXE/DLL file do.")
        machine, num_sections, timestamp, _sym_ptr, _sym_num, \
            size_opt, characteristics = struct.unpack(
                "<HHIIIHH", handle.read(20))
        opt_start = handle.tell()
        opt = handle.read(size_opt)
        if len(opt) < 72:
            raise InspectorError("PE optional header adhoora hai.")
        magic = struct.unpack_from("<H", opt, 0)[0]
        bits = "64-bit" if magic == 0x20B else "32-bit"
        subsystem_id = struct.unpack_from("<H", opt, 68)[0]
        entry_point = struct.unpack_from("<I", opt, 16)[0]
        size_image = struct.unpack_from("<I", opt, 56)[0]
        size_headers = struct.unpack_from("<I", opt, 60)[0]
        dll_chars = struct.unpack_from("<H", opt, 70)[0]
        if magic == 0x10B:
            num_rva = struct.unpack_from("<I", opt, 92)[0]
            dd_offset = 96
        else:
            num_rva = struct.unpack_from("<I", opt, 108)[0]
            dd_offset = 112
        directories = {}
        for index in range(min(num_rva, 16)):
            at = dd_offset + index * 8
            if at + 8 > len(opt):
                break
            rva, size = struct.unpack_from("<II", opt, at)
            directories[index] = (rva, size)

        sections = []
        for _index in range(num_sections):
            raw = handle.read(40)
            if len(raw) < 40:
                break
            name = raw[:8].split(b"\x00", 1)[0].decode(
                "ascii", "replace").strip()
            virtual_size, virtual_address, raw_size, raw_pointer = \
                struct.unpack_from("<IIII", raw, 8)
            flags = struct.unpack_from("<I", raw, 36)[0]
            sections.append({
                "name": name, "virtual_size": virtual_size,
                "virtual_address": virtual_address, "raw_size": raw_size,
                "raw_pointer": raw_pointer, "characteristics": flags,
            })

        imports = {}
        import_rva, import_size = directories.get(1, (0, 0))
        if import_rva:
            desc_off = _rva_to_offset(import_rva, sections, size_headers)
            if desc_off is not None:
                for _index in range(120):
                    handle.seek(desc_off)
                    desc = handle.read(20)
                    if len(desc) < 20 or not any(desc):
                        break
                    orig_thunk, _stamp, _fwd, name_rva, first_thunk = \
                        struct.unpack("<IIIII", desc)
                    dll = ""
                    if name_rva:
                        name_off = _rva_to_offset(
                            name_rva, sections, size_headers)
                        if name_off is not None:
                            dll = _read_c_string(handle, name_off, 120)
                    if dll:
                        functions = []
                        thunk_rva = orig_thunk or first_thunk
                        thunk_off = _rva_to_offset(
                            thunk_rva, sections, size_headers) \
                            if thunk_rva else None
                        if thunk_off is not None:
                            step = 8 if magic == 0x20B else 4
                            for _fn in range(80):
                                handle.seek(thunk_off + _fn * step)
                                raw_thunk = handle.read(step)
                                if len(raw_thunk) < step:
                                    break
                                value = int.from_bytes(raw_thunk, "little")
                                if value == 0:
                                    break
                                high = 1 << (step * 8 - 1)
                                if value & high:
                                    functions.append(
                                        "ordinal_{0}".format(value & 0xFFFF))
                                    continue
                                fn_off = _rva_to_offset(
                                    value, sections, size_headers)
                                if fn_off is None:
                                    break
                                handle.seek(fn_off + 2)
                                name_bytes = handle.read(120).split(
                                    b"\x00", 1)[0]
                                fn_name = name_bytes.decode(
                                    "utf-8", "replace").strip()
                                if not fn_name:
                                    break
                                functions.append(fn_name)
                        imports[dll] = functions[:20]
                    desc_off += 20

        security_rva, security_size = directories.get(4, (0, 0))
        com_rva, com_size = directories.get(14, (0, 0))
        resource_rva, resource_size = directories.get(2, (0, 0))
        signature = "No digital signature found"
        signature_bytes = 0
        if security_size:
            signature_bytes = security_size
            signature = "Digital signature present ({0} bytes, not verified)".format(
                security_size)
            cert_off = security_rva
            if 0 < cert_off < file_size:
                handle.seek(cert_off)
                cert_head = handle.read(8)
                if len(cert_head) == 8:
                    _length, _rev, cert_type = struct.unpack(
                        "<IHH", cert_head)
                    if cert_type == 2:
                        signature = ("Digital signature present "
                                     "(PKCS#7, {0} bytes, not verified)"
                                     .format(security_size))

        scan_bytes = min(file_size, MAX_STRINGS_BYTES)
        handle.seek(0)
        raw_data = handle.read(scan_bytes)

    ascii_strings, wide_strings = _extract_strings(raw_data)
    all_strings = wide_strings + ascii_strings
    urls = []
    for text in all_strings:
        for url in URL_RE.findall(text):
            if url not in urls and len(urls) < 20:
                urls.append(url)

    version_info = {}
    version_keys = ("ProductName", "FileDescription", "CompanyName",
                    "FileVersion", "ProductVersion", "OriginalFilename",
                    "InternalName")
    for index, text in enumerate(all_strings):
        if text in version_keys and text not in version_info:
            for follow in all_strings[index + 1:index + 4]:
                if follow and follow not in version_keys:
                    version_info[text] = follow[:160]
                    break

    dll_names = sorted(imports.keys())
    lower_data = raw_data.lower()
    frameworks = []
    if com_rva and com_size or b"mscoree.dll" in lower_data \
            or b"bsjb" in lower_data:
        frameworks.append(".NET (C# ya VB.NET)")
    if b"electron.asar" in lower_data or b"app.asar" in lower_data \
            or b"electron" in lower_data:
        frameworks.append("Electron")
    if b"pyinstaller" in lower_data or b"pyz-00.pyz" in lower_data \
            or b"pyi-runtime" in lower_data:
        frameworks.append("Python (PyInstaller)")
    if b"go build id" in lower_data or b"runtime.main" in lower_data:
        frameworks.append("Go")
    if b"rust_eh_personality" in lower_data or b"rustc" in lower_data:
        frameworks.append("Rust")
    if not frameworks:
        if any(name.lower().startswith(("msvcp", "vcruntime", "ucrtbase"))
               for name in dll_names) or "kernel32.dll" in \
                [name.lower() for name in dll_names]:
            frameworks.append("C/C++ (MSVC)")
        else:
            frameworks.append("Native Windows program")
    framework = ", ".join(frameworks)
    app_name = (version_info.get("ProductName")
                or version_info.get("FileDescription")
                or path.stem)

    features = []
    if urls:
        features.append("URLs/network strings found")
    if any(name.lower() in ("ws2_32.dll", "wininet.dll", "winhttp.dll",
                            "urlmon.dll") for name in dll_names):
        features.append("Network access")
    if any(name.lower() in ("user32.dll", "gdi32.dll", "comctl32.dll",
                            "dwmapi.dll") for name in dll_names):
        features.append("Desktop window/UI")
    if any("crypt" in name.lower() for name in dll_names):
        features.append("Crypto APIs")
    if any(name.lower() in ("shell32.dll", "advapi32.dll")
           for name in dll_names):
        features.append("File/system access")
    if not features:
        features.append("Basic Windows program")

    libraries = list(dll_names)
    if not libraries:
        libraries = ["(imports nahi mile)"]
    for item in frameworks:
        if item not in libraries:
            libraries.append(item)

    timestamp_text = "pata nahi"
    try:
        timestamp_text = time.strftime(
            "%Y-%m-%d %H:%M:%S UTC", time.gmtime(timestamp))
    except (OSError, ValueError, OverflowError):
        pass

    summary = (
        "{0} ek Windows program hai ({1}, {2}{3}). "
        "Banaya gaya: {4}. Isme {5} imported DLLs hain. "
        "Signature: {6}.".format(
            app_name, bits, PE_MACHINES.get(machine, "machine {0}".format(machine)),
            ", " + PE_SUBSYSTEMS.get(subsystem_id, "subsystem {0}".format(
                subsystem_id)),
            framework, len(dll_names), signature.lower()))

    screens = [
        "Windows program: screens tabhi dikhte hain jab app khud khule.",
        "Subsystem: {0}".format(
            PE_SUBSYSTEMS.get(subsystem_id, str(subsystem_id))),
    ]

    details = {
        "file": str(path), "size": file_size,
        "size_human": _human_size(file_size), "bits": bits,
        "machine": PE_MACHINES.get(machine, str(machine)),
        "subsystem": PE_SUBSYSTEMS.get(subsystem_id, str(subsystem_id)),
        "entry_point": entry_point, "size_image": size_image,
        "timestamp": timestamp_text, "sections": sections,
        "imports": imports, "dlls": dll_names, "frameworks": frameworks,
        "urls": urls, "version_info": version_info,
        "strings_sample": (wide_strings[:15] + ascii_strings[:15])[:25],
        "signature": signature, "signature_bytes": signature_bytes,
        "has_resources": bool(resource_rva and resource_size),
        "dll_characteristics": dll_chars,
    }
    report = {
        "schema": 1, "kind": "windows", "target": str(path),
        "app_name": app_name, "analysed_at": _now(), "summary": summary,
        "screens": screens, "libraries": libraries,
        "build": "{0}; PE {1} {2} ({3}). Compiled for {4}.".format(
            framework, magic == 0x20B and "32+" or "32", bits,
            PE_MACHINES.get(machine, str(machine)), timestamp_text),
        "features": features, "details": details, "warnings": [],
        "plan": {}, "safety": SAFETY_TEXT,
    }
    report["plan"] = make_plan("windows", report)
    report["format"] = "pe"
    try:
        extras = rea_native.inspect_pe_extras(
            path, raw_data, sections, directories, size_headers, entry_point,
            sum(len(value) for value in imports.values()))
        rea_native.enrich_pe(report, path, raw_data, extras)
    except Exception as exc:
        rea_evidence.add_limitation(
            report, "PE extra metadata read nahi hua: {0}".format(exc))
    if file_size > len(raw_data):
        rea_evidence.add_limitation(
            report, "File {0} bytes hai; strings/extra scan pehle {1} bytes "
            "tak bounded tha.".format(file_size, len(raw_data)))
    rea_evidence.add_finding(
        report, "format-detected", "Format detected by magic bytes", "info",
        "PE: DOS MZ header + PE\\0\\0 signature at e_lfanew.",
        [rea_evidence.make_evidence(
            str(path), "PE signature", offset=pe_offset, snippet="PE\\0\\0")],
        category="format")
    return rea_evidence.finalize_report(report)


def analyse_pe(path):
    """Alias that reads an EXE/DLL and returns the full report."""
    return parse_pe(path)


# ------------------------------------------------------------- iPhone IPA
def analyse_ipa(path):
    path = Path(path)
    if not path.is_file():
        raise InspectorError(
            "IPA file mili nahi: {0}".format(path), fix="Sahi IPA path do.")
    try:
        archive = zipfile.ZipFile(str(path))
    except (zipfile.BadZipFile, OSError) as exc:
        raise InspectorError(
            "IPA zip file nahi khul rahi: {0}".format(exc),
            fix="Poori IPA file chuno.")
    warnings = []
    info = {}
    frameworks = []
    with archive:
        names = [item.filename for item in archive.infolist()[:MAX_APK_ENTRIES]]
        plist_name = next((
            name for name in names
            if name.startswith("Payload/") and
            name.count("/") == 2 and name.endswith(".app/Info.plist")), None)
        if plist_name:
            try:
                raw = archive.read(plist_name)[:2 * 1024 * 1024]
                loaded = plistlib.loads(raw)
                if isinstance(loaded, dict):
                    info = loaded
            except Exception as exc:
                warnings.append("Info.plist padha nahi ja saka: {0}".format(exc))
        else:
            warnings.append("IPA me Payload/<name>.app/Info.plist nahi mila.")
        for name in names:
            match = re.search(r"Payload/[^/]+\.app/Frameworks/([^/]+)\.framework/",
                              name)
            if match and match.group(1) not in frameworks:
                frameworks.append(match.group(1))
        extensions = sorted({
            re.search(r"PlugIns/([^/]+\.appex)/", name).group(1)
            for name in names if re.search(r"PlugIns/([^/]+\.appex)/", name)
        })
        app_folder = ""
        app_bundle = ""
        if plist_name:
            parts = plist_name.split("/")
            app_folder = parts[1]
            app_bundle = app_folder[:-4] if app_folder.endswith(".app") \
                else app_folder

    name = (info.get("CFBundleDisplayName") or info.get("CFBundleName")
            or app_bundle or path.stem)
    bundle_id = info.get("CFBundleIdentifier", "")
    version = info.get("CFBundleShortVersionString", "")
    build = info.get("CFBundleVersion", "")
    min_os = info.get("MinimumOSVersion", "")

    libraries = frameworks or []
    libraries.append("iOS system frameworks (UIKit etc.)")

    summary = (
        "{0} ek iPhone/iPad app hai (bundle {1}, version {2}{3}). "
        "Minimum iOS: {4}. IPA me {5} framework(s) hain. "
        "Detail seemit hai: sirf file structure aur Info.plist dikhte hain."
        .format(name, bundle_id or "pata nahi", version or "pata nahi",
                " ({0})".format(build) if build else "",
                min_os or "pata nahi", len(frameworks)))

    details = {
        "file": str(path), "size": path.stat().st_size,
        "size_human": _human_size(path.stat().st_size),
        "bundle_id": bundle_id, "version": version, "build": build,
        "min_os": min_os, "display_name": info.get("CFBundleDisplayName", ""),
        "bundle_name": info.get("CFBundleName", ""),
        "executable": info.get("CFBundleExecutable", ""),
        "url_schemes": [
            item for item in (info.get("CFBundleURLTypes") or [])
            if isinstance(item, dict)
        ][:5],
        "frameworks": frameworks, "extensions": extensions,
        "plist_keys": sorted(info.keys())[:40],
        "entries": len(names),
        "files_sample": names[:40],
        "limits": [
            "IPA me sirf ZIP structure aur Info.plist padhe jaate hain.",
            "iOS code decrypt ya decompile WAVE nahi karta.",
            "App Store app ka license ya login bypass nahi hota.",
            "Aage badhne ke liye Mac + Xcode + Apple developer account chahiye.",
        ],
    }
    report = {
        "schema": 1, "kind": "ios", "target": str(path),
        "app_name": name, "analysed_at": _now(), "summary": summary,
        "screens": [
            "iOS screens storyboard/UIKit code me hote hain; IPA se list "
            "nahi ban sakti."
        ],
        "libraries": libraries,
        "build": "iOS app (Swift/Objective-C likely), App Store/Xcode "
                 "signing. Bundle: {0}.".format(bundle_id or "pata nahi"),
        "features": [
            "Bundle ID: {0}".format(bundle_id or "pata nahi"),
            "Version: {0}".format(version or "pata nahi"),
            "{0} framework(s)".format(len(frameworks)),
            "{0} app extension(s)".format(len(extensions)),
        ],
        "details": details, "warnings": warnings,
        "plan": {}, "safety": SAFETY_TEXT,
    }
    report["plan"] = make_plan("ios", report)
    report["format"] = "ipa"
    rea_evidence.add_finding(
        report, "format-detected", "Format detected by magic bytes", "info",
        "IPA: ZIP signature + Payload/*.app/Info.plist entry.",
        [rea_evidence.make_evidence(
            str(path), "IPA payload entry", entry="Payload/.../Info.plist",
            snippet=bundle_id or app_bundle or "Payload")],
        category="format")
    rea_evidence.add_finding(
        report, "ipa-plist", "Info.plist metadata", "info",
        "Bundle {0}, version {1} ({2}), minimum iOS {3}.".format(
            bundle_id or "-", version or "-", build or "-",
            min_os or "-"),
        [rea_evidence.make_evidence(
            str(path), "Info.plist key/value", entry="Payload/.../Info.plist",
            snippet="CFBundleIdentifier={0}".format(bundle_id or "-"))],
        category="ios")
    if frameworks:
        rea_evidence.add_finding(
            report, "ipa-frameworks", "Embedded frameworks", "info",
            "{0} framework(s): {1}".format(
                len(frameworks), ", ".join(frameworks[:10])),
            [rea_evidence.make_evidence(
                str(path), "framework binary entry",
                entry="Frameworks/", snippet=frameworks[0])],
            category="ios")
    if extensions:
        rea_evidence.add_finding(
            report, "ipa-extensions", "App extensions", "info",
            "{0} extension(s): {1}".format(
                len(extensions), ", ".join(extensions[:10])),
            [rea_evidence.make_evidence(
                str(path), "PlugIns entry", entry="PlugIns/",
                snippet=extensions[0])], category="ios")
    rea_evidence.add_limitation(
        report, "IPA me sirf ZIP structure aur Info.plist padhe jaate hain; "
                "binary/code sections ka static analysis nahi hua.")
    rea_evidence.add_limitation(
        report, "iOS app encrypted ho ya FairPlay-protected ho to code "
                "content observe nahi hota; WAVE decrypt nahi karta.")
    return rea_evidence.finalize_report(report)


# ------------------------------------------------------ JAR / ZIP / folder
def _simple_archive_report(path, kind, format_id):
    path = Path(path)
    try:
        with zipfile.ZipFile(str(path)) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos[:MAX_APK_ENTRIES]]
            manifest = ""
            if "META-INF/MANIFEST.MF" in names:
                try:
                    manifest = archive.read("META-INF/MANIFEST.MF")[:200000].decode(
                        "utf-8", "replace")
                except Exception:
                    manifest = ""
    except (zipfile.BadZipFile, OSError) as exc:
        raise InspectorError("ZIP archive nahi khul rahi: {0}".format(exc))
    manifest_fields = {}
    for line in manifest.splitlines():
        if ":" in line and not line.startswith(" "):
            key, value = line.split(":", 1)
            manifest_fields[key.strip()] = value.strip()[:200]
    classes = [name for name in names if name.endswith(".class")]
    entries = [{"name": info.filename, "size": getattr(info, "file_size", 0)}
               for info in infos[:min(len(infos), 500)]]
    total = sum(getattr(info, "file_size", 0) for info in infos)
    extensions = {}
    for name in names:
        ext = Path(name).suffix.lower() or "(none)"
        extensions[ext] = extensions.get(ext, 0) + 1
    app_name = (manifest_fields.get("Implementation-Title")
                or manifest_fields.get("Bundle-Name")
                or path.stem)
    report = {
        "schema": 1, "kind": kind, "format": format_id,
        "target": str(path), "app_name": app_name, "analysed_at": _now(),
        "summary": "{0}: {1} archive, {2} entries, {3} uncompressed.".format(
            path.name, kind.upper(), len(infos), _human_size(total)),
        "screens": [],
        "libraries": ["{0} (.class files)".format(len(classes))]
        if classes else ["ZIP archive"],
        "build": "ZIP container read; manifest and entry table only.",
        "features": ["{0} entries".format(len(infos)),
                     "{0} .class files".format(len(classes))],
        "details": {
            "file": str(path), "size": path.stat().st_size,
            "size_human": _human_size(path.stat().st_size),
            "entries": len(infos), "uncompressed": total,
            "manifest": manifest_fields,
            "classes": classes[:200],
            "extensions": dict(sorted(extensions.items(),
                                      key=lambda item: -item[1])[:16]),
            "files_sample": entries[:60],
        },
        "warnings": [], "plan": {}, "safety": SAFETY_TEXT,
        "findings": [], "limitations": [],
    }
    if manifest_fields:
        rea_evidence.add_finding(
            report, "jar-manifest" if kind == "jar" else "zip-manifest",
            "MANIFEST.MF metadata", "info",
            "; ".join("{0}={1}".format(k, v)
                      for k, v in list(manifest_fields.items())[:8]),
            [rea_evidence.make_evidence(
                str(path), "MANIFEST.MF entry", entry="META-INF/MANIFEST.MF",
                snippet="; ".join("{0}={1}".format(k, v)
                                  for k, v in list(manifest_fields.items())[:3]))],
            category=kind)
    rea_evidence.add_finding(
        report, "archive-entries", "Archive entries", "info",
        "{0} entry(ies), top extensions: {1}.".format(
            len(infos), ", ".join("{0} x{1}".format(k, v)
                                  for k, v in list(
                                      sorted(extensions.items(),
                                             key=lambda item: -item[1]))[:8])),
        [rea_evidence.make_evidence(
            str(path), "ZIP entry", entry=(names[0] if names else "."),
            snippet="entry count={0}".format(len(infos)))],
        category=kind)
    if kind == "jar":
        if classes:
            rea_evidence.add_finding(
                report, "jar-classes", "Java classes in JAR", "info",
                "{0} class file(s): {1}".format(
                    len(classes), ", ".join(classes[:10])),
                [rea_evidence.make_evidence(
                    str(path), "class entry in JAR", entry=classes[0],
                    snippet=classes[0])], category="jar")
        rea_evidence.add_limitation(
            report, "JAR me bytecode decompile/disassemble nahi kiya; class "
                    "names aur manifest tak hi claim hai.")
    else:
        rea_evidence.add_limitation(
            report, "Generic ZIP me file contents analyse nahi hue; sirf "
                    "central directory/entry table padha gaya.")
    rea_evidence.add_limitation(
        report, "Archive encrypted/obfuscated entries ho sakte hain; password "
                "ya encryption ko WAVE bypass nahi karta.")
    rea_evidence.add_finding(
        report, "format-detected", "Format detected by magic bytes", "info",
        "ZIP local header signature; package: {0}.".format(kind),
        [rea_evidence.make_evidence(
            str(path), "ZIP signature", offset=0, snippet="50 4b 03 04")],
        category="format")
    report["plan"] = make_plan(kind, report)
    return rea_evidence.finalize_report(report)


def analyse_jar(path):
    return _simple_archive_report(path, "jar", "jar")


def analyse_zip(path):
    return _simple_archive_report(path, "zip", "zip")


def analyse_folder(path, fmt="folder"):
    path = Path(path)
    files = []
    total = 0
    extensions = {}
    for item in sorted(path.rglob("*")):
        if not item.is_file():
            continue
        rel = str(item.relative_to(path)).replace("\\", "/")
        if any(part in ("node_modules", ".git") for part in item.parts):
            continue
        if len(files) >= 500:
            break
        size = item.stat().st_size
        total += size
        ext = item.suffix.lower() or "(none)"
        extensions[ext] = extensions.get(ext, 0) + 1
        files.append({"path": rel, "size": size})
    files.sort(key=lambda item: -item["size"])
    app_name = path.name or "folder"
    report = {
        "schema": 1, "kind": "folder", "format": fmt,
        "target": str(path), "app_name": app_name, "analysed_at": _now(),
        "summary": "{0}: folder with {1} file(s), {2} total.".format(
            path.name, len(files), _human_size(total)),
        "screens": [], "libraries": [],
        "build": "Folder structure read; files are not executed.",
        "features": ["{0} file(s)".format(len(files))],
        "details": {
            "file": str(path), "size": total,
            "size_human": _human_size(total), "files": files[:120],
            "extensions": dict(sorted(extensions.items(),
                                      key=lambda item: -item[1])[:16]),
        },
        "warnings": [], "plan": {}, "safety": SAFETY_TEXT,
        "findings": [], "limitations": [],
    }
    rea_evidence.add_finding(
        report, "folder-files", "Folder inventory", "info",
        "{0} file(s), {1}; extensions: {2}.".format(
            len(files), _human_size(total),
            ", ".join("{0} x{1}".format(k, v)
                      for k, v in list(sorted(
                          extensions.items(),
                          key=lambda item: -item[1]))[:8])),
        [rea_evidence.make_evidence(
            str(path), "directory entry", entry=".",
            snippet="files={0}".format(len(files)))],
        category="folder")
    rea_evidence.add_finding(
        report, "format-detected", "Format detected by file type", "info",
        "Directory target: {0}".format(path),
        [rea_evidence.make_evidence(
            str(path), "directory on disk", entry=".", snippet=path.name)],
        category="format")
    rea_evidence.add_limitation(
        report, "Folder me file contents run/parse nahi kiye (sirf listing); "
                "JS/Electron folder hone par package.json ke saath alag "
                "javascript analysis hoti hai.")
    rea_evidence.add_limitation(
        report, "node_modules/.git skip kiye gaye; 500 files ke baad analysis "
                "rok di gayi.")
    report["plan"] = make_plan("folder", report)
    return rea_evidence.finalize_report(report)


# --------------------------------------------------------------- website
class _PageParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.headings = []
        self.scripts = []
        self.links = []
        self.meta = {}
        self.forms = 0
        self._in_title = False
        self._in_heading = None
        self._heading_text = []

    def handle_starttag(self, tag, attrs):
        attrs = {key.lower(): (value or "") for key, value in attrs}
        if tag == "title":
            self._in_title = True
        elif tag in ("h1", "h2", "h3"):
            self._in_heading = tag
            self._heading_text = []
        elif tag == "script" and attrs.get("src"):
            self.scripts.append(attrs["src"])
        elif tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        elif tag == "meta":
            name = attrs.get("name") or attrs.get("property") or ""
            if name and attrs.get("content"):
                self.meta[name.lower()] = attrs["content"]
        elif tag == "form":
            self.forms += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in ("h1", "h2", "h3") and self._in_heading == tag:
            text = " ".join("".join(self._heading_text).split())
            if text:
                self.headings.append(text[:120])
            self._in_heading = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._in_heading:
            self._heading_text.append(data)


def parse_html(html_text):
    parser = _PageParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    return {
        "title": " ".join(parser.title.split()),
        "headings": parser.headings[:30],
        "scripts": parser.scripts[:50],
        "links": parser.links[:200],
        "meta": parser.meta,
        "forms": parser.forms,
    }


def detect_website_framework(html_text, scripts, meta):
    text = (html_text or "").lower()
    script_text = " ".join(scripts).lower()
    found = []
    checks = (
        ("Next.js", ("__next_data__", "/_next/")),
        ("React", ("react-dom", "react.js", "data-reactroot",
                   "__react", "react.production")),
        ("Vue", ("vue.js", "vue.global", "data-v-", "__vue__")),
        ("Angular", ("angular.min.js", "angular.js", "ng-version")),
        ("WordPress", ("wp-content", "wp-includes", "wp-json")),
        ("Svelte", ("svelte", "__sveltekit")),
    )
    haystack = text + " " + script_text
    for name, needles in checks:
        if any(needle in haystack for needle in needles):
            found.append(name)
    generator = (meta or {}).get("generator", "")
    if "wordpress" in generator.lower() and "WordPress" not in found:
        found.append("WordPress")
    return found


def _website_routes(links, base_url):
    base = urllib.parse.urlsplit(base_url)
    routes = []
    for link in links or []:
        try:
            parts = urllib.parse.urlsplit(
                urllib.parse.urljoin(base_url, link))
        except ValueError:
            continue
        if parts.scheme not in ("http", "https"):
            continue
        if parts.hostname and base.hostname and \
                parts.hostname.lower() != base.hostname.lower():
            continue
        path = parts.path or "/"
        if re.search(r"\.(png|jpe?g|gif|svg|css|js|ico|woff2?|pdf)$",
                     path, re.I):
            continue
        if path not in routes:
            routes.append(path)
        if len(routes) >= 40:
            break
    return routes


def _probe_website(url):
    """Open the URL in Chromium, read the DOM, save screenshots."""
    url = browser.normalise_url(url)
    browser_setup.ensure_ready()
    shots = []
    try:
        session = browser.session()
        title = session.open(url)
        page = session._page
        final_url = getattr(page, "url", url) or url
        html_text = page.content()[:500000]
        try:
            scripts = page.eval_on_selector_all(
                "script[src]", "els => els.map(e => e.src)") or []
        except Exception:
            scripts = []
        try:
            links = page.eval_on_selector_all(
                "a[href]", "els => els.map(e => e.href)") or []
        except Exception:
            links = []
        requests = []
        try:
            requests = page.evaluate(
                "() => performance.getEntriesByType('resource')"
                ".map(e => ({url: e.name, type: e.initiatorType}))") or []
        except Exception:
            requests = []
        cookies = []
        try:
            cookies = page.context.cookies() or []
        except Exception:
            cookies = []
        headers = {}
        try:
            headers = page.evaluate(
                "async () => { const r = await fetch(location.href, "
                "{method: 'GET', credentials: 'omit'}); "
                "return Object.fromEntries(r.headers.entries()); }") or {}
        except Exception:
            headers = {}
        inline_scripts = []
        try:
            inline_scripts = page.eval_on_selector_all(
                "script:not([src])",
                "els => els.map(e => e.textContent)") or []
        except Exception:
            inline_scripts = []
        source_maps = []
        for script in scripts:
            if ".map" in script:
                source_maps.append({"url": script, "found": True})
        for text in inline_scripts:
            for match in re.finditer(
                    r"sourceMappingURL\s*=\s*([^\s'\"*]+)", text or ""):
                source_maps.append({"url": match.group(1), "found": True,
                                    "inline": True})
        source_map_texts = {}
        try:
            for item in source_maps[:6]:
                url = urllib.parse.urljoin(final_url, item["url"])
                if urllib.parse.urlsplit(url).hostname != \
                        urllib.parse.urlsplit(final_url).hostname:
                    continue
                response = page.request.get(url, timeout=8000)
                if response.ok:
                    source_map_texts[url] = response.text()[:2000000]
                    source_map_texts[item["url"]] = source_map_texts[url]
        except Exception:
            pass
        folder = Path(config.REPORTS_DIR) / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        slug = _slug(urllib.parse.urlsplit(final_url).hostname or "site")
        desktop = folder / "{0}-{1}-desktop.png".format(slug, stamp)
        try:
            session.screenshot(str(desktop))
            shots.append(str(desktop))
            try:
                page.set_viewport_size({"width": 390, "height": 844})
                mobile = folder / "{0}-{1}-mobile.png".format(slug, stamp)
                session.screenshot(str(mobile))
                shots.append(str(mobile))
                page.set_viewport_size({"width": 1280, "height": 800})
            except Exception:
                pass
        except Exception:
            pass
        return {
            "url": url, "final_url": final_url, "title": title,
            "html": html_text, "scripts": scripts, "links": links,
            "screenshots": shots, "source": "chromium",
            "requests": requests, "headers": headers, "cookies": cookies,
            "inline_scripts": inline_scripts, "source_maps": source_maps,
            "source_map_texts": source_map_texts,
        }
    except browser.BrowserError as exc:
        # No browser: read the page text over plain HTTP as a fallback.
        try:
            page = web.fetch(url)
        except web.WebError as web_exc:
            raise InspectorError(
                "Website khuli nahi: {0}".format(web_exc),
                fix=str(getattr(web_exc, "fix", "") or
                        "python -m wave setup"))
        return {
            "url": url, "final_url": page.get("url", url),
            "title": page.get("title", ""),
            "html": page.get("html", "") or page.get("text", ""),
            "scripts": [], "links": [], "screenshots": [],
            "requests": [], "headers": page.get("headers") or {},
            "cookies": page.get("cookies") or [],
            "source": "http fallback",
            "browser_note": str(exc),
        }


def analyse_website(url, probe=None):
    url = browser.normalise_url(url)
    probe = probe or _probe_website
    data = probe(url) or {}
    html_text = data.get("html") or ""
    parsed = parse_html(html_text)
    title = data.get("title") or parsed["title"] or \
        urllib.parse.urlsplit(url).hostname or url
    scripts = list(data.get("scripts") or []) + parsed["scripts"]
    links = list(data.get("links") or [])
    final_url = data.get("final_url") or url
    frameworks = detect_website_framework(
        html_text, scripts, parsed["meta"])
    routes = _website_routes(links, final_url)
    headings = parsed["headings"]

    screens = []
    if headings:
        screens = headings[:12]
    else:
        screens = ["{0} (page)".format(title)]
    libraries = []
    for item in frameworks:
        libraries.append(item)
    for script in scripts[:20]:
        name = urllib.parse.urlsplit(script).path.rsplit("/", 1)[-1]
        if name and name not in libraries:
            libraries.append(name)
    generator = parsed["meta"].get("generator")
    if generator:
        libraries.append("generator: {0}".format(generator[:60]))
    if not libraries:
        libraries = ["Plain HTML/CSS/JS"]

    features = []
    if parsed["forms"]:
        features.append("{0} form(s)/input".format(parsed["forms"]))
    if routes:
        features.append("{0} in-site route(s)".format(len(routes)))
    if scripts:
        features.append("{0} script(s)".format(len(scripts)))
    if parsed["meta"].get("description"):
        features.append("Meta description present")
    if data.get("screenshots"):
        features.append("{0} screenshot(s) saved".format(
            len(data["screenshots"])))
    if not features:
        features.append("Static web page")

    framework_text = ", ".join(frameworks) or "plain HTML/CSS/JS"
    summary = (
        "{0} ek website hai ({1}). Isme {2} heading/screen, {3} route(s) "
        "aur {4} script(s) dikhe. Framework: {5}.".format(
            title, final_url, len(headings), len(routes), len(scripts),
            framework_text))

    warnings = []
    if data.get("browser_note"):
        warnings.append(
            "Chromium se nahi khuli, HTTP fallback hua: {0}".format(
                data["browser_note"]))
    details = {
        "url": url, "final_url": final_url, "title": title,
        "framework": frameworks, "scripts": scripts[:30],
        "routes": routes, "headings": headings[:30],
        "meta": parsed["meta"], "forms": parsed["forms"],
        "screenshots": data.get("screenshots", []),
        "source": data.get("source", "probe"),
        "html_size": len(html_text),
    }
    report = {
        "schema": 1, "kind": "website", "target": url,
        "app_name": title, "analysed_at": _now(), "summary": summary,
        "screens": screens, "libraries": libraries,
        "build": "Website: {0}. {1}".format(
            framework_text,
            "Screenshots Chromium se liye gaye." if data.get("screenshots")
            else "Screenshots nahi liye gaye."),
        "features": features, "details": details, "warnings": warnings,
        "plan": {}, "safety": SAFETY_TEXT,
    }
    report["plan"] = make_plan("website", report)
    report["format"] = "website"
    rea_web.enrich_website(report, url, final_url, html_text, parsed, data)
    rea_evidence.add_finding(
        report, "format-detected", "Format detected by URL scheme", "info",
        "Website URL: {0}".format(final_url),
        [rea_evidence.make_evidence(
            final_url, "HTTP(S) URL", snippet=final_url[:160])],
        category="format")
    return rea_evidence.finalize_report(report)


# ------------------------------------------------------------------- plan
def make_plan(kind, report):
    """Small build plan: what to make, which files, which library."""
    name = report.get("app_name") or "App"
    features = report.get("features") or []
    frameworks = []
    if kind == "android":
        framework = report.get("details", {}).get("framework", "")
        plan = {
            "goal": "Android app jaisa feature: {0}.".format(name),
            "files": [
                "app/src/main/AndroidManifest.xml",
                "app/src/main/java/.../MainActivity.kt",
                "app/build.gradle",
            ],
            "library": "Kotlin + Android SDK"
                       + (" (screens: activities)" if
                          report.get("screens") else ""),
            "steps": [
                "Screens list karo aur har screen ka ek layout banao.",
                "Permissions sirf zaroori rakho.",
                "WAVE dev mode me Android project banao ya Android Studio kholo.",
                "Build APK aur phone par test karo.",
            ],
        }
    elif kind == "windows":
        framework = report.get("details", {}).get("frameworks") or []
        if any(".NET" in item for item in framework):
            library = ".NET (WPF/WinForms)"
        elif any("Electron" in item for item in framework):
            library = "Electron (HTML/CSS/JS)"
        elif any("Python" in item for item in framework):
            library = "Python + tkinter ya PySide"
        else:
            library = "C++ (Win32) ya Python + tkinter"
        plan = {
            "goal": "Windows app jaisa feature: {0}.".format(name),
            "files": [
                "app.py (ya main.cs / main.cpp)",
                "assets/",
                "build script",
            ],
            "library": library,
            "steps": [
                "App ki main screen aur buttons list karo.",
                "WAVE me `new app <folder> --windows` se project banao.",
                "Features ek-ek karke add karo.",
                "PyInstaller se exe banao: `wave build <folder>`.",
            ],
        }
    elif kind == "javascript":
        plan = {
            "goal": "JS/Electron app jaisa feature: {0}.".format(name),
            "files": ["package.json", "main.js", "preload.js", "index.html"],
            "library": "Electron (ya plain HTML/CSS/JS)",
            "steps": [
                "Main/renderer entry aur IPC channels list karo.",
                "nodeIntegration off rakho, contextIsolation on.",
                "WAVE me `new app <folder>` se project banao.",
                "`preview` se check karo.",
            ],
        }
    elif kind in ("elf", "macho"):
        plan = {
            "goal": "Native binary jaisa tool: {0}.".format(name),
            "files": ["main.c", "Makefile"],
            "library": "C/C++ (ya Rust/Go)",
            "steps": [
                "Sections aur symbols se features samjho.",
                "WAVE me `new app <folder>` ya C project banao.",
                "`build` se compile karo.",
            ],
        }
    elif kind in ("jar", "zip", "folder"):
        plan = {
            "goal": "Archive/folder jaisa structure: {0}.".format(name),
            "files": ["README.md", "src/"],
            "library": "Python ya Java (source dekh kar chuno)",
            "steps": [
                "Entries list karo aur main files pehchano.",
                "WAVE me naya project banao aur files add karo.",
                "`run` ya `build` se check karo.",
            ],
        }
    elif kind == "website":
        frameworks = report.get("details", {}).get("framework") or []
        if "Next.js" in frameworks or "React" in frameworks:
            library = "HTML/CSS/JS (ya React agar build chahiye)"
        elif "WordPress" in frameworks:
            library = "Static HTML/CSS/JS (ya WordPress)"
        else:
            library = "Plain HTML/CSS/JS"
        plan = {
            "goal": "Website jaisa feature: {0}.".format(name),
            "files": ["index.html", "style.css", "script.js"],
            "library": library,
            "steps": [
                "Routes list karo: {0}.".format(
                    ", ".join(report.get("details", {}).get("routes", [])[:5])
                    or "/"),
                "Har route ke liye ek page ya section banao.",
                "WAVE me `new website <folder>` se shuru karo.",
                "`preview` se check karo aur `build` se dist banao.",
            ],
        }
    else:  # ios
        plan = {
            "goal": "iOS app jaisa feature: {0}.".format(name),
            "files": ["ios/App/Info.plist", "ios/App/AppDelegate.swift"],
            "library": "Swift + UIKit/SwiftUI (Mac + Xcode chahiye)",
            "steps": [
                "iOS build ke liye Mac aur Xcode chahiye; Windows par nahi.",
                "WAVE me pehle website ya Android version banao.",
                "Baad me Xcode me same screens banao.",
            ],
        }
    plan["features_seen"] = features[:6]
    return plan


# --------------------------------------------------------------- renders
def render_report(report, cached=False):
    lines = []
    lines.append("# WAVE App Inspector Report")
    lines.append("")
    lines.append("App: {0}".format(report.get("app_name") or "?"))
    lines.append("Kind: {0}".format(report.get("kind") or "?"))
    lines.append("Format: {0}".format(report.get("format") or report.get("kind") or "?"))
    lines.append("Target: {0}".format(report.get("target") or "?"))
    lines.append("Analysed: {0}{1}".format(
        report.get("analysed_at") or "?", "  (cached)" if cached else ""))
    lines.append("")
    lines.append("Summary: {0}".format(report.get("summary") or ""))

    def section(title, items):
        lines.append("")
        lines.append("## " + title)
        if not items:
            lines.append("- (kuch nahi mila)")
        for item in items:
            lines.append("- {0}".format(item))

    lines.append("")
    lines.append("## Ye app kya karti hai")
    lines.append(report.get("summary") or "(summary nahi)")

    section("Screens kaunse hain", report.get("screens") or [])
    section("Kaunsi libraries use hui", report.get("libraries") or [])

    lines.append("")
    lines.append("## Kaise bani")
    lines.append(report.get("build") or "(pata nahi)")
    details = report.get("details") or {}
    if report.get("kind") == "android":
        lines.append("- Package: {0}".format(details.get("package") or "-"))
        lines.append("- Version: {0} (code {1})".format(
            details.get("version_name") or "-",
            details.get("version_code") or "-"))
        lines.append("- SDK: min {0}, target {1}".format(
            details.get("min_sdk") or "-", details.get("target_sdk") or "-"))
        lines.append("- Permissions: {0}".format(
            ", ".join(details.get("permissions") or []) or "-"))
        lines.append("- Files: {0} entries, {1}".format(
            details.get("structure", {}).get("entries", 0),
            details.get("size_human", "-")))
    elif report.get("kind") == "windows":
        lines.append("- Machine: {0}, {1}".format(
            details.get("machine") or "-", details.get("bits") or "-"))
        lines.append("- Subsystem: {0}".format(details.get("subsystem") or "-"))
        lines.append("- Signature: {0}".format(
            details.get("signature") or "-"))
        lines.append("- DLLs: {0}".format(
            ", ".join(details.get("dlls") or []) or "-"))
        urls = details.get("urls") or []
        if urls:
            lines.append("- URLs: {0}".format(", ".join(urls[:8])))
        version_info = details.get("version_info") or {}
        if version_info:
            lines.append("- Version info: {0}".format(
                ", ".join("{0}={1}".format(k, v)
                          for k, v in list(version_info.items())[:6])))
    elif report.get("kind") == "website":
        lines.append("- URL: {0}".format(details.get("final_url") or "-"))
        lines.append("- Framework: {0}".format(
            ", ".join(details.get("framework") or []) or "plain HTML"))
        routes = details.get("routes") or []
        if routes:
            lines.append("- Routes: {0}".format(", ".join(routes[:12])))
        shots = details.get("screenshots") or []
        if shots:
            lines.append("- Screenshots:")
            for shot in shots[:4]:
                lines.append("  - {0}".format(shot))
        lines.append("- Network requests: {0}".format(
            len(details.get("network_requests") or [])))
        lines.append("- Third-party domains: {0}".format(
            ", ".join(details.get("third_party_domains") or []) or "-"))
        lines.append("- Forms: {0}, cookies: {1}, headers: {2}".format(
            len(details.get("forms_detail") or []),
            len(details.get("cookies") or []),
            len(details.get("headers") or {})))
        if details.get("source_maps"):
            lines.append("- Source maps: {0}".format(
                ", ".join(str(item.get("url"))
                          for item in details["source_maps"][:6])))
    elif report.get("kind") == "ios":
        lines.append("- Bundle ID: {0}".format(
            details.get("bundle_id") or "-"))
        lines.append("- Version: {0} ({1})".format(
            details.get("version") or "-", details.get("build") or "-"))
        lines.append("- Minimum iOS: {0}".format(
            details.get("min_os") or "-"))
        for limit in details.get("limits") or []:
            lines.append("- Limit: {0}".format(limit))
    elif report.get("kind") in ("elf", "macho"):
        lines.append("- Machine: {0}, {1}-bit, {2} endian".format(
            details.get("machine") or "-", details.get("bits") or "-",
            details.get("endian") or "-"))
        if details.get("sections"):
            lines.append("- Sections: {0}".format(
                ", ".join(str(item.get("name") or "?")
                          for item in details["sections"][:12])))
        if details.get("symbols"):
            lines.append("- Symbols: {0}".format(
                ", ".join(str(item.get("name") or "?")
                          for item in details["symbols"][:12])))
    elif report.get("kind") == "javascript":
        lines.append("- Electron: {0}".format(
            "yes" if details.get("electron") else "no/none"))
        lines.append("- Main: {0}".format(details.get("main") or "-"))
        lines.append("- Dependencies: {0}".format(
            ", ".join(list(details.get("dependencies") or {})[:12]) or "-"))
        channels = details.get("ipc_channels") or {}
        if channels:
            lines.append("- IPC channels: {0}".format(
                ", ".join(list(channels)[:12])))
        flags = details.get("flags") or {}
        if flags:
            lines.append("- Security flags: {0}".format(
                "; ".join("{0}={1}".format(
                    key, "on" if value.get("enabled") else (
                        "off" if value.get("disabled") else "not set"))
                    for key, value in flags.items())))
        urls = details.get("urls") or []
        if urls:
            lines.append("- URLs: {0}".format(", ".join(urls[:8])))
    elif report.get("kind") in ("jar", "zip", "folder"):
        lines.append("- Entries/files: {0}, size {1}".format(
            details.get("entries") or len(details.get("files") or []),
            details.get("size_human") or "-"))
        if details.get("manifest"):
            lines.append("- Manifest: {0}".format(
                ", ".join("{0}={1}".format(k, v)
                          for k, v in list(details["manifest"].items())[:6])))

    section("Kaunse features isme hain", report.get("features") or [])

    lines.extend(rea_evidence.render_findings_lines(report))
    lines.extend(rea_evidence.render_limitations_lines(report))

    plan = report.get("plan") or {}
    lines.append("")
    lines.append("## Isi jaisa feature WAVE me banane ka plan")
    lines.append("Goal: {0}".format(plan.get("goal") or "-"))
    lines.append("Files:")
    for item in plan.get("files") or []:
        lines.append("- {0}".format(item))
    lines.append("Library: {0}".format(plan.get("library") or "-"))
    if plan.get("features_seen"):
        lines.append("Features from report: {0}".format(
            ", ".join(plan["features_seen"])))
    lines.append("Steps:")
    for index, step in enumerate(plan.get("steps") or [], 1):
        lines.append("{0}. {1}".format(index, step))

    warnings = report.get("warnings") or []
    if warnings:
        lines.append("")
        lines.append("## Warnings")
        for warning in warnings:
            lines.append("- {0}".format(warning))

    lines.append("")
    lines.append("## Safety")
    lines.append(report.get("safety") or SAFETY_TEXT)
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------- cache / save
def reports_dir():
    return Path(config.REPORTS_DIR)


def _cache_path(kind, target):
    if kind == "website":
        raw = "url:" + target
    else:
        path = Path(target)
        stat = path.stat()
        raw = "{0}:{1}:{2}:{3}".format(
            kind, path.resolve(), stat.st_size, int(stat.st_mtime))
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return Path(config.INSPECT_CACHE_DIR) / (digest + ".json")


def _read_cache(kind, target):
    try:
        path = _cache_path(kind, target)
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        report = payload.get("report")
        if isinstance(report, dict) and report.get("schema") == 1:
            return payload
    except Exception:
        return None
    return None


def _write_cache(kind, target, report, report_path):
    try:
        path = _cache_path(kind, target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "report": report, "report_path": report_path,
        }, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def save_report(report):
    folder = reports_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = "inspect-{0}-{1}".format(
        _slug(report.get("app_name") or report.get("kind") or "app"), stamp)
    candidate = folder / base
    counter = 2
    while candidate.with_suffix(".md").exists():
        candidate = folder / "{0}-{1}".format(base, counter)
        counter += 1
    md_path = candidate.with_suffix(".md")
    json_path = candidate.with_suffix(".json")
    md_path.write_text(render_report(report) + "\n", encoding="utf-8")
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return str(md_path), str(json_path)


def latest_report():
    folder = reports_dir()
    if not folder.is_dir():
        return None
    reports = sorted(folder.glob("*.json"),
                     key=lambda item: item.stat().st_mtime, reverse=True)
    for item in reports:
        try:
            data = json.loads(item.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("schema") == 1:
                data["_report_path"] = str(item.with_suffix(".md"))
                return data
        except Exception:
            continue
    return None


def analyse_target(target, deep=False, fresh=False, request="",
                   probe=None):
    """Analyse one supported target and save the evidence report."""
    target = check_request(target, request)
    try:
        info = rea_formats.detect_target(target)
    except ValueError:
        raise InspectorError(
            "Ye target samajh nahi aaya: {0}".format(target),
            fix="APK, EXE, IPA, JAR, ELF, Mach-O, JS/Electron, folder "
                "ya http(s) URL do.")
    kind = info["kind"]
    _progress("format {0} detected ({1})".format(
        info.get("format") or kind, kind))
    if not target.lower().startswith(("http://", "https://")):
        path = Path(target).expanduser()
        if not (path.is_file() or path.is_dir()):
            raise InspectorError(
                "File mili nahi: {0}".format(path),
                fix="Sahi path do, jaise: inspect D:/Apps/demo.apk")
        target = str(path)
    if kind == "website":
        target = browser.normalise_url(target)

    cached_payload = None if fresh else _read_cache(kind, target)
    cached = cached_payload is not None
    if cached:
        _progress("cached report mila; file dobara nahi padhi")
        report = cached_payload["report"]
        md_path = cached_payload.get("report_path") or ""
        if not md_path or not Path(md_path).is_file():
            md_path, _json = save_report(report)
            _write_cache(kind, target, report, md_path)
    else:
        _progress("reading {0} (static, read-only; sample run nahi hota)"
                  .format(kind))
        if kind == "android":
            report = analyse_apk(target, deep=deep)
        elif kind == "windows":
            report = analyse_pe(target)
        elif kind == "ios":
            report = analyse_ipa(target)
        elif kind == "website":
            report = analyse_website(target, probe=probe)
        elif kind == "jar":
            report = analyse_jar(target)
        elif kind == "zip":
            report = analyse_zip(target)
        elif kind == "folder":
            report = analyse_folder(target)
        elif kind == "elf":
            report = rea_native.inspect_elf(target)
            report["kind"] = "elf"
        elif kind == "macho":
            report = rea_native.inspect_macho(target)
            report["kind"] = "macho"
        elif kind == "javascript":
            report = rea_javascript.inspect_javascript(
                target, fmt=info.get("format") or "javascript")
        else:
            raise InspectorError("Format support nahi hai: {0}".format(kind))
        report["kind"] = kind
        report["format"] = info.get("format") or report.get("format") or kind
        if not report.get("plan"):
            report["plan"] = make_plan(kind, report)
        if not report.get("safety"):
            report["safety"] = SAFETY_TEXT
        report = rea_evidence.finalize_report(report)
        report["analysed_at"] = _now()
        md_path, _json = save_report(report)
        _progress("findings={0}, limitations={1}; report saved".format(
            len(report.get("findings") or []),
            len(report.get("limitations") or [])))
        _write_cache(kind, target, report, md_path)
        memory_id = memory.safe_add(
            "Inspected {0} {1}: {2} Report: {3}".format(
                kind, report.get("app_name") or target,
                (report.get("summary") or "")[:180], md_path),
            kind="code", source="inspect")
        report["_memory_id"] = memory_id
    return {
        "report": report, "path": md_path, "cached": cached,
        "kind": kind,
        "memory_id": report.get("_memory_id"),
    }


# ------------------------------------------------------------ agent tools
def _spec(name, description, properties, required):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOL_SPECS = [
    _spec(
        "app_inspect",
        "Inspect an APK, Windows EXE, iPhone IPA or website that UD sir owns "
        "or is allowed to inspect. Returns a clear report and saves it. "
        "Never use it for cracking, license bypass, password/login breaking "
        "or pirated apps.",
        {
            "target": {"type": "string",
                       "description": "File path or http(s) URL."},
            "deep": {"type": "boolean",
                     "description": "Use on-demand tools (Android only)."},
            "request": {"type": "string",
                        "description": "UD sir's request text, for safety."},
        },
        ["target"],
    ),
]


def _tool_inspect(args, request=""):
    target = str(args.get("target") or "").strip()
    combined = (str(args.get("request") or "") + " " + (request or "")).strip()
    deep = bool(args.get("deep"))
    try:
        result = analyse_target(target, deep=deep, request=combined)
    except InspectorError as exc:
        return "Error: {0}".format(exc)
    report = result["report"]
    return (
        "OK: {0} report saved: {1}\n{2}\nScreens: {3}\nLibraries: {4}"
        .format(report.get("kind"), result["path"],
                (report.get("summary") or "")[:300],
                ", ".join(report.get("screens") or [])[:200],
                ", ".join(report.get("libraries") or [])[:200])
    )


HANDLERS = {"app_inspect": _tool_inspect}


def dispatch(name, arguments, _request=""):
    handler = HANDLERS.get((name or "").strip())
    if handler is None:
        return "Error: aisa inspector tool nahi hai: {0}".format(name)
    arguments = arguments if isinstance(arguments, dict) else {}
    try:
        return handler(arguments, _request)
    except Exception as exc:
        return "Error: inspector tool me problem hui: {0}".format(exc)

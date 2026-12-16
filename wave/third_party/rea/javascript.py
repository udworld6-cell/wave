"""JavaScript/Electron static inspection, adapted from REA (MIT).

REA sources adapted:
- src/electron/ElectronFuseReader.ts (Electron executable/package identity)
- src/artifacts/javascript/JavaScriptArtifactFiles.ts (JS/HTML/JSON file
  classification inside a folder or archive)
- src/javascript/sourceMaps/TraceSourceMap.ts (sourceMappingURL discovery)

REA analyses the full JavaScript graph with a worker.  WAVE keeps a lighter
static port: package.json, entries, dependencies, Electron window security
flags, IPC channel names, embedded URLs and source-map links.  Files are read
only, never run.
"""

import json
import re
import time
import zipfile
from pathlib import Path

from .evidence import add_finding, add_limitation, make_evidence

JS_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".html", ".htm")
URL_RE = re.compile(r"https?://[^\s\"'<>)\]}`]+")
IPC_RE = re.compile(
    r"ipc(?:Main|Renderer)\s*\.\s*(on|once|handle|handleOnce|send|sendSync|"
    r"invoke|addListener)\s*\(\s*['\"]([^'\"]+)['\"]")
FLAG_RE = {
    "nodeIntegration": re.compile(r"nodeIntegration\s*:\s*(true|false)"),
    "contextIsolation": re.compile(r"contextIsolation\s*:\s*(true|false)"),
    "webSecurity": re.compile(r"webSecurity\s*:\s*(true|false)"),
    "sandbox": re.compile(r"sandbox\s*:\s*(true|false)"),
    "enableRemoteModule": re.compile(
        r"enableRemoteModule\s*:\s*(true|false)"),
}
SOURCE_MAP_RE = re.compile(r"sourceMappingURL\s*=\s*([^\s'\"*]+)")


def _line_info(text, pos):
    line = text.count("\n", 0, pos) + 1
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    if end < 0:
        end = min(len(text), pos + 160)
    return line, start, text[start:end].strip()[:160]


def _read_sources(path):
    """Return [(label, text, archive_entry_or_None, size)] from a target."""
    sources = []
    limitations = []
    path = Path(path)
    if path.is_dir():
        files = [item for item in path.rglob("*") if item.is_file()]
        files.sort(key=lambda item: str(item))
        kept = 0
        for item in files:
            rel = str(item.relative_to(path)).replace("\\", "/")
            if any(part in ("node_modules", ".git", "dist", "build", ".next")
                   for part in item.parts):
                continue
            if item.suffix.lower() not in JS_SUFFIXES and \
                    item.name != "package.json":
                continue
            if kept >= 120:
                limitations.append(
                    "Folder me 120 files ke baad analysis ruk gayi; baaki "
                    "files unread hain.")
                break
            try:
                if item.stat().st_size > 2 * 1024 * 1024:
                    limitations.append(
                        "{0} 2 MiB se bada hai; skip kiya.".format(rel))
                    continue
                text = item.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                limitations.append("{0} read nahi hua: {1}".format(rel, exc))
                continue
            sources.append((rel, text, None, item.stat().st_size))
            kept += 1
        if any((path / "node_modules").is_dir()
               for _ in [0]):
            limitations.append(
                "node_modules/ files bundled dependencies ke liye scan nahi "
                "kiye; package.json dependency list authoritative hai.")
    elif path.is_file() and zipfile.is_zipfile(str(path)):
        try:
            with zipfile.ZipFile(str(path)) as archive:
                for info in archive.infolist()[:2000]:
                    name = info.filename
                    if info.is_dir() or info.file_size > 2 * 1024 * 1024:
                        continue
                    if not (name.lower().endswith(JS_SUFFIXES) or
                            name.rsplit("/", 1)[-1] == "package.json"):
                        continue
                    if len(sources) >= 120:
                        limitations.append(
                            "Archive me 120 files ke baad analysis ruk gayi.")
                        break
                    try:
                        text = archive.read(name).decode("utf-8", "replace")
                    except Exception as exc:
                        limitations.append("{0} read nahi hua: {1}".format(
                            name, exc))
                        continue
                    sources.append((name, text, name, info.file_size))
        except Exception as exc:
            limitations.append("Archive read nahi hui: {0}".format(exc))
    elif path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        sources.append((path.name, text, None, path.stat().st_size))
    return sources, limitations


def inspect_javascript(path, fmt="javascript"):
    """Static read of a JS folder, JS archive or one JS/package.json file."""
    path = Path(path)
    sources, limitations = _read_sources(path)
    package = {}
    package_source = None
    for label, text, entry, _size in sources:
        if label.rsplit("/", 1)[-1] == "package.json":
            try:
                data = json.loads(text)
                if isinstance(data, dict):
                    package = data
                    package_source = (label, entry, text)
                    break
            except Exception:
                limitations.append("{0} valid JSON nahi hai.".format(label))
    deps = {}
    for key in ("dependencies", "devDependencies", "peerDependencies",
                "optionalDependencies"):
        if isinstance(package.get(key), dict):
            deps[key] = package[key]
    flat_deps = {}
    for value in deps.values():
        flat_deps.update(value)
    electron = "electron" in flat_deps or "electron-builder" in flat_deps or \
        "electron" in str(package.get("name", "")).lower()
    main_entry = package.get("main") or ""
    renderer_entries = []
    for key in ("browser", "renderer", "window"):
        value = package.get(key)
        if isinstance(value, str) and value:
            renderer_entries.append(value)
    scripts = package.get("scripts") if isinstance(
        package.get("scripts"), dict) else {}
    if "electron" in str(scripts).lower() and not electron:
        electron = True
    for label, text, _entry, _size in sources:
        if label.lower().endswith((".html", ".htm")):
            scripts_found = re.findall(
                r"<script[^>]+src=[\"']([^\"']+)[\"']", text, re.I)
            renderer_entries.extend(scripts_found)
    renderer_entries = list(dict.fromkeys(renderer_entries))[:20]

    flags = {}
    flag_evidence = []
    ipc_channels = {}
    urls = []
    source_maps = []
    minified = []
    for label, text, entry, _size in sources:
        for name, regex in FLAG_RE.items():
            for match in regex.finditer(text):
                value = match.group(1) == "true"
                line, line_start, snippet = _line_info(text, match.start())
                flags.setdefault(name, []).append(
                    {"value": value, "file": label, "line": line})
                flag_evidence.append(make_evidence(
                    str(path), "{0} setting".format(name), entry=entry,
                    offset=match.start(), snippet="{0} (line {1})".format(
                        snippet, line)))
        for match in IPC_RE.finditer(text):
            method, channel = match.group(1), match.group(2)
            item = ipc_channels.setdefault(channel, {"methods": [],
                                                      "files": []})
            if method not in item["methods"]:
                item["methods"].append(method)
            if label not in item["files"]:
                item["files"].append(label)
        for match in URL_RE.finditer(text):
            url = match.group(0).rstrip(".,;")
            if url not in urls:
                urls.append(url)
            if len(urls) >= 80:
                break
        for match in SOURCE_MAP_RE.finditer(text):
            line, _start, snippet = _line_info(text, match.start())
            source_maps.append({
                "file": label, "entry": entry, "offset": match.start(),
                "url": match.group(1).strip(), "line": line,
                "snippet": snippet,
            })
        for line in text.splitlines():
            if len(line) > 600:
                minified.append(label)
                break

    flags_summary = {}
    for name, values in flags.items():
        explicit = [item for item in values if item["value"] is not None]
        flags_summary[name] = {
            "values": values[:12],
            "enabled": any(item["value"] for item in explicit),
            "disabled": bool(explicit) and all(
                not item["value"] for item in explicit),
        }
    node_integration = flags_summary.get("nodeIntegration", {}).get("enabled")
    context_isolated = flags_summary.get(
        "contextIsolation", {}).get("enabled")
    web_security_off = flags_summary.get(
        "webSecurity", {}).get("disabled")

    name = package.get("name") or path.stem
    version = package.get("version") or ""
    app_name = "{0}{1}".format(name, " " + version if version else "")
    report = {
        "schema": 1, "kind": "javascript", "format": fmt,
        "target": str(path), "app_name": app_name,
        "analysed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "summary": "{0}: {1} JavaScript/Electron bundle. Main entry: {2}. "
                   "{3} dependencies, {4} IPC channel(s), {5} URL(s).".format(
                       app_name, "Electron" if electron else "Node/JS",
                       main_entry or "(none)", len(flat_deps),
                       len(ipc_channels), len(urls)),
        "screens": renderer_entries[:10] or [
            "(renderer HTML entry nahi mila)"],
        "libraries": list(flat_deps.keys())[:40] + (
            ["Electron"] if electron else []),
        "build": "Node/Electron bundle; package.json + static JS scan.",
        "features": [
            "{0} dependency(ies)".format(len(flat_deps)),
            "{0} IPC channel(s)".format(len(ipc_channels)),
            "{0} embedded URL(s)".format(len(urls)),
        ],
        "details": {
            "file": str(path), "package_name": package.get("name") or "",
            "version": version, "electron": electron,
            "main": main_entry, "renderer_entries": renderer_entries,
            "dependencies": flat_deps, "scripts": scripts,
            "flags": flags_summary, "ipc_channels": ipc_channels,
            "urls": urls[:80], "source_maps": source_maps[:40],
            "files_scanned": [item[0] for item in sources[:60]],
        },
        "warnings": [], "plan": {}, "safety": "",
    }
    if package_source:
        label, entry, text = package_source
        add_finding(
            report, "js-package", "package.json metadata", "info",
            "name={0}, version={1}, main={2}, dependencies={3}.".format(
                package.get("name") or "-", version or "-",
                main_entry or "-", ", ".join(list(flat_deps)[:10]) or "-"),
            [make_evidence(str(path), "package.json fields", entry=entry,
                           offset=0, snippet="name={0} main={1}".format(
                               package.get("name") or "-", main_entry or "-"))],
            category="javascript")
    else:
        add_limitation(
            report, "package.json nahi mila; bundle identity aur dependency "
                    "list claim nahi ki.")
    if flag_evidence:
        add_finding(
            report, "js-electron-settings", "Electron window security flags",
            "high" if (node_integration or context_isolated is False or
                       web_security_off) else "info",
            "nodeIntegration={0}, contextIsolation={1}, webSecurity={2}.".format(
                flags_summary.get("nodeIntegration", {}).get("enabled"),
                flags_summary.get("contextIsolation", {}).get("enabled"),
                flags_summary.get("webSecurity", {}).get("disabled") and "off"
                or "on/default"),
            flag_evidence[:8], category="javascript")
    if node_integration:
        add_finding(
            report, "js-node-integration",
            "nodeIntegration enabled", "high",
            "Renderer process me Node.js APIs available hain; XSS se code "
            "execution risk badhta hai.",
            [item for item in flag_evidence if "nodeIntegration" in item["detail"]][:4],
            category="javascript")
    if context_isolated is False:
        add_finding(
            report, "js-context-isolation",
            "contextIsolation disabled", "high",
            "contextIsolation=false renderer/preload ke beech isolation hata "
            "deta hai.",
            [item for item in flag_evidence if "contextIsolation" in item["detail"]][:4],
            category="javascript")
    if web_security_off:
        add_finding(
            report, "js-web-security",
            "webSecurity disabled", "high",
            "webSecurity=false same-origin/CORS checks band karta hai.",
            [item for item in flag_evidence if "webSecurity" in item["detail"]][:4],
            category="javascript")
    if electron and not flags:
        add_limitation(
            report, "Electron package detected, lekin window security flags "
                    "source me nahi mile; Electron defaults assume kiye gaye "
                    "nahi.")
    if ipc_channels:
        items = [make_evidence(
            str(path), "IPC listener/registration", entry=info["files"][0],
            snippet="{0} via {1}".format(channel, ", ".join(info["methods"])))
            for channel, info in list(ipc_channels.items())[:6]]
        add_finding(
            report, "js-ipc", "IPC channels", "info",
            "{0} channel(s): {1}".format(
                len(ipc_channels), ", ".join(list(ipc_channels)[:12])),
            items, category="javascript")
    if urls:
        add_finding(
            report, "js-urls", "Embedded URLs", "info",
            "{0} URL(s); sample: {1}".format(
                len(urls), ", ".join(urls[:8])),
            [make_evidence(str(path), "URL string in JS/HTML",
                           entry=(sources[0][2] if sources else None),
                           snippet=urls[0])],
            category="javascript")
    if source_maps:
        add_finding(
            report, "js-sourcemaps", "Source map references", "info",
            "{0} sourceMappingURL reference(s): {1}".format(
                len(source_maps), ", ".join(item["url"] for item in source_maps[:5])),
            [make_evidence(str(path), "sourceMappingURL comment",
                           entry=item.get("entry"), offset=item["offset"],
                           snippet=item["url"])
             for item in source_maps[:4]],
            category="javascript")
        add_limitation(
            report, "Source map links mile; map contents decode karke original "
                    "source recover nahi kiya gaya.")
    if minified:
        add_limitation(
            report, "Minified/long-line JS detected ({0}); variable names "
                    "obfuscated ho sakte hain, static reading limited hai."
                    .format(", ".join(minified[:3])))
    add_limitation(
        report, "JavaScript/Electron static read hai; app code run nahi kiya "
                "gaya, isliye dynamic IPC/network behaviour verify nahi hua.")
    for item in limitations[:20]:
        add_limitation(report, item)
    return report

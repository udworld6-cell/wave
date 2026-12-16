"""Magic-byte and file-type detection, ported from REA (MIT).

REA sources adapted:
- src/domain/zipPackageFormat.ts (ZIP signatures and package families)
- src/domain/binaryContainer.ts (ELF magic)
- src/domain/dosMz.ts (DOS MZ magic)
- src/domain/apple/machoContainer.ts (thin and FAT Mach-O magic)
- src/domain/artifactFormatRecognition.ts (recognizer order)

WAVE adds package identification by ZIP entries (APK/IPA/JAR/JS bundle),
because REA resolves those through its artifact inventory layer.
"""

import json
import struct
import zipfile
from pathlib import Path

from .evidence import make_evidence

ZIP_SIGNATURES = (
    b"\x50\x4b\x03\x04",
    b"\x50\x4b\x05\x06",
    b"\x50\x4b\x06\x06",
    b"\x50\x4b\x07\x08",
)
ELF_MAGIC = b"\x7f\x45\x4c\x46"
DEX_MAGIC = b"dex\n"
THIN_MACHO_MAGICS = (0xFEEDFACE, 0xFEEDFACF, 0xCEFAEDFE, 0xCFFAEDFE)
FAT_MACHO_MAGICS = (0xCAFEBABE, 0xCAFEBABF, 0xBEBAFECA, 0xBFBAFECA)

FORMAT_KIND = {
    "apk": "android", "ipa": "ios", "pe": "windows", "mz": "windows",
    "elf": "elf", "macho": "macho", "mach-o-universal": "macho",
    "jar": "jar", "javascript": "javascript", "js-bundle": "javascript",
    "electron": "javascript", "javascript-folder": "javascript",
    "website": "website", "folder": "folder", "zip": "zip", "dex": "android",
}


def magic_update(update, name, declared, found=None, offset=None, entry=None):
    """Build the small magic evidence block used by every detected target."""
    update["format"] = name
    update["kind"] = FORMAT_KIND.get(name, name)
    update["evidence"] = [make_evidence(
        str(update.get("path") or declared), "magic bytes for {0}".format(name),
        offset=0 if offset is None else offset, entry=entry,
        snippet=found if found is not None else declared)]


def has_zip_signature(data):
    return len(data) >= 4 and data[:4] in ZIP_SIGNATURES


def sniff_executable(data):
    """Return (format, offset, snippet) for ELF/MZ/PE/DEX/Mach-O or None."""
    if data[:4] == ELF_MAGIC:
        return ("elf", 0, "7f 45 4c 46")
    if data[:2] == b"MZ":
        if len(data) >= 64:
            pe_off = struct.unpack_from("<I", data, 0x3C)[0]
            if 0 <= pe_off <= len(data) - 4 and \
                    data[pe_off:pe_off + 4] == b"PE\x00\x00":
                return ("pe", pe_off, "PE\\0\\0 @ 0x{0:x}".format(pe_off))
        return ("mz", 0, "4d 5a")
    if data[:4] == DEX_MAGIC and len(data) >= 8:
        return ("dex", 0, data[:8].decode("ascii", "replace"))
    if len(data) >= 4:
        magic = struct.unpack_from(">I", data, 0)[0]
        if magic in THIN_MACHO_MAGICS:
            return ("macho", 0, "0x{0:08x}".format(magic))
        if magic in FAT_MACHO_MAGICS:
            return ("mach-o-universal", 0, "0x{0:08x}".format(magic))
    return None


def _zip_manifest(archive):
    try:
        raw = archive.read("package.json")[:200000]
        data = json.loads(raw.decode("utf-8", "replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _zip_details(path, tmp):
    """Classify a ZIP package by its central directory (not extension)."""
    try:
        archive = zipfile.ZipFile(str(path))
    except (zipfile.BadZipFile, OSError):
        return None, None, []
    with archive:
        names = archive.namelist()
        lower = {name.lower() for name in names}
        evidence = [
            make_evidence(str(path), "ZIP local file header signature",
                          offset=0, snippet="50 4b 03 04"),
        ]
        package = {}
        if "package.json" in names:
            package = _zip_manifest(archive)
        if "androidmanifest.xml" in lower:
            tmp["format"], tmp["kind"] = "apk", "android"
            tmp["container"] = "zip"
            evidence.append(make_evidence(
                str(path), "APK manifest entry", entry="AndroidManifest.xml",
                snippet="AndroidManifest.xml"))
            tmp["evidence"] = evidence
            return "apk", "android", names
        if any(name.startswith("Payload/") and name.endswith("Info.plist")
               for name in names):
            tmp["format"], tmp["kind"] = "ipa", "ios"
            tmp["container"] = "zip"
            evidence.append(make_evidence(
                str(path), "IPA payload entry", entry="Payload/.../Info.plist"))
            tmp["evidence"] = evidence
            return "ipa", "ios", names
        if "meta-inf/manifest.mf" in lower and \
                (any(name.endswith(".class") for name in names)
                 or path.suffix.lower() == ".jar"):
            tmp["format"], tmp["kind"] = "jar", "jar"
            tmp["container"] = "zip"
            evidence.append(make_evidence(
                str(path), "JAR manifest entry", entry="META-INF/MANIFEST.MF"))
            tmp["evidence"] = evidence
            return "jar", "jar", names
        if package:
            deps = {}
            for key in ("dependencies", "devDependencies", "peerDependencies"):
                value = package.get(key)
                if isinstance(value, dict):
                    deps.update(value)
            electron = "electron" in deps or "electron-builder" in deps or \
                "electron" in str(package.get("name", "")).lower()
            fmt = "electron" if electron else "js-bundle"
            tmp["format"], tmp["kind"] = fmt, "javascript"
            tmp["container"] = "zip"
            evidence.append(make_evidence(
                str(path), "Node/Electron package entry", entry="package.json",
                snippet=str(package.get("name") or "package.json")))
            tmp["evidence"] = evidence
            return fmt, "javascript", names
        tmp["format"], tmp["kind"] = "zip", "zip"
        tmp["container"] = "zip"
        evidence.append(make_evidence(
            str(path), "generic ZIP archive", entry="(central directory)",
            snippet="{0} entries".format(len(names))))
        tmp["evidence"] = evidence
        return "zip", "zip", names


def detect_target(target):
    """Detect one path or URL: magic bytes first, file type and entries next.

    Returns a dict with format, kind, container, detail and evidence.
    Raises ValueError when the target is not one of the supported formats.
    """
    text = str(target or "").strip()
    low = text.lower()
    if low.startswith(("http://", "https://")):
        return {
            "path": text, "format": "website", "kind": "website",
            "container": "url", "detail": "HTTP(S) URL",
            "evidence": [make_evidence(
                text, "URL scheme is http(s)", snippet=text[:120])],
        }
    path = Path(text).expanduser()
    result = {
        "path": str(path), "format": "", "kind": "", "container": "file",
        "detail": "", "evidence": [],
    }
    if path.is_dir():
        package_path = path / "package.json"
        if package_path.is_file():
            try:
                package = json.loads(
                    package_path.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                package = {}
            deps = {}
            for key in ("dependencies", "devDependencies", "peerDependencies"):
                if isinstance(package.get(key), dict):
                    deps.update(package[key])
            electron = "electron" in deps or "electron-builder" in deps or \
                any(path.glob("**/main.js"))
            fmt = "electron" if electron else "javascript-folder"
            result.update(format=fmt, kind="javascript", container="folder",
                          detail="folder with package.json")
            result["evidence"] = [make_evidence(
                str(package_path), "Node package descriptor",
                entry="package.json", snippet=str(package.get("name") or ""))]
            return result
        result.update(format="folder", kind="folder", container="folder",
                      detail="directory")
        result["evidence"] = [make_evidence(
            str(path), "directory on disk", entry=".", snippet="folder")]
        return result
    if not path.is_file():
        suffix = path.suffix.lower()
        hints = {".apk": "apk", ".ipa": "ipa", ".jar": "jar",
                 ".exe": "pe", ".dll": "pe", ".sys": "pe", ".ocx": "pe"}
        if suffix in hints:
            fmt = hints[suffix]
            result.update(format=fmt, kind=FORMAT_KIND.get(fmt, fmt))
            result["evidence"] = [make_evidence(
                str(path), "file extension hint (file not read)",
                snippet=path.name)]
            return result
        raise ValueError("target not found")
    try:
        with open(path, "rb") as handle:
            head = handle.read(65536)
    except OSError as exc:
        raise ValueError(str(exc))
    result["size"] = path.stat().st_size
    if has_zip_signature(head):
        fmt, kind, _names = _zip_details(path, result)
        if fmt:
            result.setdefault("detail", "ZIP package: {0}".format(fmt))
            return result
    sniffed = sniff_executable(head)
    if sniffed:
        fmt, offset, snippet = sniffed
        if fmt == "mz" and path.suffix.lower() in (".exe", ".dll", ".sys", ".ocx"):
            # A broken PE keeps the Windows kind so the parser gives a clean
            # "PE header nahi mila" error.
            result.update(format="pe", kind="windows")
        else:
            result.update(format=fmt, kind=FORMAT_KIND.get(fmt, fmt))
        result["evidence"] = [make_evidence(
            str(path), "magic bytes at file start", offset=offset,
            snippet=snippet)]
        return result
    suffix = path.suffix.lower()
    if suffix in (".js", ".mjs", ".cjs"):
        result.update(format="javascript", kind="javascript", container="file",
                      detail="JavaScript source file")
        result["evidence"] = [make_evidence(
            str(path), "JavaScript file extension", snippet=path.name)]
        return result
    if path.name.lower() == "package.json":
        result.update(format="javascript", kind="javascript", container="file",
                      detail="Node package.json")
        result["evidence"] = [make_evidence(
            str(path), "package.json file", snippet=path.name)]
        return result
    # Extension hints only keep old error paths clean; magic remains primary.
    if suffix in (".apk", ".ipa", ".jar", ".exe", ".dll", ".sys", ".ocx"):
        hinted = {".apk": "apk", ".ipa": "ipa", ".jar": "jar",
                  ".exe": "pe", ".dll": "pe", ".sys": "pe", ".ocx": "pe"}
        fmt = hinted[suffix]
        result.update(format=fmt, kind=FORMAT_KIND.get(fmt, fmt))
        result["evidence"] = [make_evidence(
            str(path), "file extension hint (magic not found)",
            snippet=path.name)]
        return result
    raise ValueError("unknown format")

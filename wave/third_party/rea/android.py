"""APK static readers ported from REA (MIT, Copyright (c) 2026 morluto).

REA sources adapted:
- src/android/AndroidManifestComponents.ts (component name resolution,
  exported literal and Android export defaults, provider authorities,
  intent-filter action/category collection)
- src/apkSignature/ApkSignatureProvider.ts and
  src/domain/apkSignature/* (v1 certificate entries and APK Signing Block
  scheme markers)
- src/domain/android/dexTypes.ts / manifest component bounds (DEX string,
  type and class tables; WAVE reads the header and tables directly)

The readers only read files.  They never load or run app code.
"""

import hashlib
import re
import struct
import zipfile

from .evidence import add_finding, add_limitation, make_evidence

ANDROID_KINDS = ("activity", "activity-alias", "service", "receiver", "provider")
DANGEROUS_PERMS = {
    "READ_SMS": "high", "RECEIVE_SMS": "high", "SEND_SMS": "high",
    "READ_CONTACTS": "medium", "WRITE_CONTACTS": "medium",
    "ACCESS_FINE_LOCATION": "medium", "RECORD_AUDIO": "medium",
    "CAMERA": "medium", "READ_PHONE_STATE": "medium", "CALL_PHONE": "high",
    "READ_CALL_LOG": "high", "READ_EXTERNAL_STORAGE": "low",
    "WRITE_EXTERNAL_STORAGE": "medium", "REQUEST_INSTALL_PACKAGES": "high",
    "SYSTEM_ALERT_WINDOW": "high", "BIND_ACCESSIBILITY_SERVICE": "high",
    "QUERY_ALL_PACKAGES": "medium", "POST_NOTIFICATIONS": "low",
    "READ_MEDIA_IMAGES": "low", "READ_MEDIA_VIDEO": "low",
    "READ_MEDIA_AUDIO": "low", "ACCESS_BACKGROUND_LOCATION": "high",
}


def _attr(attrs, name):
    for key in (name, "android:" + name):
        if key in attrs:
            return attrs[key]
    for key, value in attrs.items():
        if key.rsplit(":", 1)[-1] == name:
            return value
    return None


def _android_attr(item, name):
    # Plain XML flattens android:foo to foo; binary AXML also uses foo.
    return item.get("attrs", {}).get(name)


def _resolve_name(package, declared):
    if declared.startswith("."):
        return "{0}{1}".format(package or "", declared)
    if "." not in declared and package:
        return "{0}.{1}".format(package, declared)
    return declared


def _target_sdk_number(target_sdk):
    try:
        value = int(str(target_sdk), 0)
        return value if value >= 1 else None
    except (TypeError, ValueError):
        return None


def _component_details(node):
    actions, categories = [], []
    filters = 0
    action_filter = False
    for child in node.get("children", []):
        if child.get("name") != "intent-filter":
            continue
        filters += 1
        has_action = False
        for leaf in child.get("children", []):
            if leaf.get("name") == "action":
                value = _android_attr(leaf, "name")
                if value:
                    has_action = True
                    if value not in actions:
                        actions.append(value)
            elif leaf.get("name") == "category":
                value = _android_attr(leaf, "name")
                if value and value not in categories:
                    categories.append(value)
        if has_action:
            action_filter = True
    return {
        "intent_filter_count": filters, "actions": actions[:64],
        "categories": categories[:64], "action_filter": action_filter,
    }


def component_inventory(elements, package, target_sdk):
    """Build the bounded component inventory with REA's export defaults."""
    roots = []
    stack = []
    for item in elements or []:
        node = {"name": item.get("name", ""), "attrs": item.get("attrs") or {},
                "depth": item.get("depth", 0), "children": []}
        while stack and stack[-1]["depth"] >= node["depth"]:
            stack.pop()
        if stack:
            stack[-1]["children"].append(node)
        else:
            roots.append(node)
        stack.append(node)
    application = None
    for root in roots:
        if root["name"] == "manifest":
            for child in root["children"]:
                if child["name"] == "application":
                    application = child
                    break
    if application is None:
        return []
    target = _target_sdk_number(target_sdk)
    app_permission = _android_attr(application, "permission") or None
    items = []
    for node in application["children"]:
        kind = node["name"]
        if kind not in ANDROID_KINDS:
            continue
        declared = _android_attr(node, "name")
        if not declared:
            continue
        details = _component_details(node)
        declared_exported = _android_attr(node, "exported")
        exported = None
        if declared_exported == "true":
            exported = True
        elif declared_exported == "false":
            exported = False
        nonliteral = declared_exported is not None and exported is None
        kept_filters = (details["intent_filter_count"] > 0
                        if kind == "service" else details["action_filter"])
        explicit_required = (declared_exported is None and target is not None
                             and target >= 31 and kept_filters)
        filtered_unknown = (declared_exported is None and target is None
                            and kept_filters)
        if exported is not None:
            default = None
        elif nonliteral or explicit_required or filtered_unknown:
            default = None
        elif kind == "provider":
            default = None if target is None else (target < 17)
        else:
            default = kept_filters
        permission = _android_attr(node, "permission")
        if permission is None and kind != "activity-alias":
            permission = app_permission
        permission = permission or None
        authorities = None
        if kind == "provider":
            raw = _android_attr(node, "authorities") or ""
            authorities = [part for part in raw.split(";") if part][:64]
        effective = exported if exported is not None else default
        items.append({
            "kind": kind, "declared_name": declared,
            "name": _resolve_name(package, declared),
            "exported": exported, "exported_default": default,
            "effective_exported": effective, "permission": permission,
            "permission_source": ("component" if _android_attr(node, "permission")
                                  else ("application" if permission else "none")),
            "intent_filter_count": details["intent_filter_count"],
            "actions": details["actions"], "categories": details["categories"],
            "authorities": authorities,
            "target_activity": (_android_attr(node, "targetActivity")
                                if kind == "activity-alias" else None),
        })
    return items


def _uleb128(data, pos):
    value, shift = 0, 0
    for _ in range(5):
        if pos >= len(data):
            return None, pos
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    return None, pos


def _mutf8(data, pos):
    end = data.find(b"\x00", pos)
    if end < 0:
        end = min(len(data), pos + 512)
    raw = data[pos:end]
    try:
        return raw.decode("utf-8", "replace")
    except Exception:
        return raw.decode("latin-1", "replace")


def parse_dex(data, max_strings=400, max_classes=200):
    """Read DEX header, string table and class definitions without executing."""
    result = {"valid": False, "strings": [], "classes": [],
              "string_count": 0, "class_count": 0}
    if len(data) < 112 or data[:4] != b"dex\n":
        return result
    try:
        file_size, header_size = struct.unpack_from("<II", data, 32)
        string_ids_size, string_ids_off = struct.unpack_from("<II", data, 56)
        type_ids_size, type_ids_off = struct.unpack_from("<II", data, 64)
        class_defs_size, class_defs_off = struct.unpack_from("<II", data, 96)
    except struct.error:
        return result
    result.update(valid=True, file_size=file_size,
                  string_count=string_ids_size, class_count=class_defs_size)
    strings = []
    if string_ids_off + 4 * min(string_ids_size, 20000) <= len(data):
        for index in range(min(string_ids_size, 16000)):
            off = struct.unpack_from("<I", data, string_ids_off + index * 4)[0]
            if off >= len(data):
                continue
            _length, pos = _uleb128(data, off)
            if pos is None or pos >= len(data):
                continue
            text = _mutf8(data, pos)
            if text and text not in strings:
                strings.append(text)
            if len(strings) >= max_strings * 4:
                break
    result["string_sample"] = strings[:max_strings]
    classes = []
    if type_ids_off + 4 * min(type_ids_size, 20000) <= len(data) and \
            class_defs_off + 32 * min(class_defs_size, 4000) <= len(data):
        # Build descriptor lookup against the string ids already read.
        def type_descriptor(type_idx):
            if type_idx >= type_ids_size:
                return ""
            entry = type_ids_off + type_idx * 4
            str_idx = struct.unpack_from("<I", data, entry)[0]
            if str_idx >= string_ids_size:
                return ""
            str_off = struct.unpack_from(
                "<I", data, string_ids_off + str_idx * 4)[0]
            if str_off >= len(data):
                return ""
            _length, pos = _uleb128(data, str_off)
            if pos is None:
                return ""
            return _mutf8(data, pos)
        for index in range(min(class_defs_size, 2000)):
            class_idx = struct.unpack_from(
                "<I", data, class_defs_off + index * 32)[0]
            name = type_descriptor(class_idx)
            if name and name not in classes:
                classes.append(name)
            if len(classes) >= max_classes:
                break
    result["classes"] = classes
    return result


def _certificate_facts(payload, location):
    """Read X.509 facts when cryptography is installed; else keep a hash."""
    facts = {"payload_sha256": hashlib.sha256(payload).hexdigest(),
             "location": location}
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives.serialization import pkcs7
        certs = []
        if payload[:1] == b"\x30":
            try:
                certs = pkcs7.load_der_pkcs7_certificates(payload)
            except Exception:
                try:
                    certs = [x509.load_der_x509_certificate(payload)]
                except Exception:
                    certs = []
        out = []
        for cert in certs[:8]:
            der = cert.public_bytes(
                __import__("cryptography.hazmat.primitives.serialization",
                           fromlist=["Encoding"]).Encoding.DER)
            out.append({
                "subject": cert.subject.rfc4514_string()[:240],
                "issuer": cert.issuer.rfc4514_string()[:240],
                "serial": format(cert.serial_number, "x")[:80],
                "not_before": str(cert.not_valid_before_utc)[:32],
                "not_after": str(cert.not_valid_after_utc)[:32],
                "sha256": hashlib.sha256(der).hexdigest(),
            })
        facts["certificates"] = out
    except Exception:
        facts["certificates"] = []
    return facts


def _signature_info(path, names):
    info = {"schemes": [], "v1_files": [], "certificates": [],
            "fingerprints": [], "v2_block": False}
    v1 = [name for name in names
          if re.match(r"META-INF/[^/]+\.(RSA|DSA|EC)$", name, re.I)]
    info["v1_files"] = v1
    if v1:
        info["schemes"].append("v1 (JAR)")
    try:
        with zipfile.ZipFile(str(path)) as archive:
            for name in v1[:8]:
                payload = archive.read(name)[:4 * 1024 * 1024]
                facts = _certificate_facts(payload, name)
                if facts.get("certificates"):
                    info["certificates"].extend(facts["certificates"])
                info["fingerprints"].append({
                    "entry": name,
                    "file_sha256": facts["payload_sha256"],
                })
    except Exception:
        pass
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, path.stat().st_size - 2 * 1024 * 1024))
            tail = handle.read()
        pos = tail.rfind(b"APK Sig Block 42")
        if pos >= 24:
            size = struct.unpack_from("<Q", tail, pos - 8)[0]
            start = pos + 8 - size
            if 8 <= start < pos:
                block = tail[start:pos + 16]
                info["v2_block"] = True
                info["schemes"].append("v2/v3 (APK Signing Block)")
                at = 8
                while at + 12 <= len(block) - 24:
                    length = struct.unpack_from("<Q", block, at)[0]
                    if length < 4 or at + 8 + length > len(block) - 24:
                        break
                    pair_id = struct.unpack_from("<I", block, at + 8)[0]
                    if pair_id == 0x7109871A and "v2" not in info["schemes"]:
                        info["schemes"].append("v2")
                    if pair_id == 0xF05368C0 and "v3" not in info["schemes"]:
                        info["schemes"].append("v3")
                    at += 8 + length
    except Exception:
        pass
    return info


def enrich(report, path, elements, names):
    """Add REA-derived APK facts, findings and limitations to a report."""
    details = report.setdefault("details", {})
    facts = details
    package = facts.get("package") or ""
    target_sdk = facts.get("target_sdk") or ""
    components = component_inventory(elements, package, target_sdk)
    details["components"] = components
    exported = [item for item in components
                if item["effective_exported"] is True]
    details["exported_components"] = exported
    manifest_entry = "AndroidManifest.xml"

    add_finding(
        report, "apk-manifest", "AndroidManifest decoded", "info",
        "Package {0}, minSdk {1}, targetSdk {2}.".format(
            package or "-", facts.get("min_sdk") or "-", target_sdk or "-"),
        [make_evidence(str(path), "AndroidManifest entry", entry=manifest_entry,
                       snippet=package or "manifest present")],
        category="android")
    if components:
        add_finding(
            report, "apk-components", "Components declared", "info",
            "{0} component(s): {1}.".format(
                len(components), ", ".join(
                    "{0}:{1}".format(item["kind"], item["name"])
                    for item in components[:12])),
            [make_evidence(str(path), "component element in AndroidManifest",
                           entry=manifest_entry,
                           snippet=components[0]["declared_name"])],
            category="android")
    for item in exported[:40]:
        protected = bool(item.get("permission"))
        risk = "low" if protected else (
            "high" if item["kind"] in ("service", "receiver", "provider")
            else "medium")
        add_finding(
            report, "apk-exported-{0}".format(item["name"]),
            "Exported {0}: {1}".format(item["kind"], item["name"]),
            risk,
            "{0} is exported (declared={1}, default={2}){3}.".format(
                item["name"], item["exported"], item["exported_default"],
                "; permission=" + str(item["permission"]) if protected
                else "; no component/application permission"),
            [make_evidence(str(path), "android:exported/default projection",
                           entry=manifest_entry,
                           snippet=item["declared_name"])],
            category="android")
    for permission in details.get("permissions") or []:
        short = permission.rsplit(".", 1)[-1]
        risk = DANGEROUS_PERMS.get(short)
        if risk:
            add_finding(
                report, "apk-permission-{0}".format(short),
                "Permission: {0}".format(permission), risk,
                "Manifest requests {0}.".format(permission),
                [make_evidence(str(path), "uses-permission element",
                               entry=manifest_entry, snippet=permission)],
                category="android")

    dex_info = []
    limitations = []
    try:
        with zipfile.ZipFile(str(path)) as archive:
            for name in names:
                if not re.match(r"classes\d*\.dex$", name):
                    continue
                try:
                    data = archive.read(name)[:8 * 1024 * 1024]
                except Exception as exc:
                    limitations.append("DEX {0} read nahi hua: {1}".format(
                        name, exc))
                    continue
                parsed = parse_dex(data)
                dex_info.append({"entry": name, **parsed})
                if parsed.get("valid"):
                    add_finding(
                        report, "dex-{0}".format(name),
                        "DEX parsed: {0}".format(name), "info",
                        "{0} string(s), {1} class definition(s); sample classes: {2}".format(
                            parsed.get("string_count", 0),
                            parsed.get("class_count", 0),
                            ", ".join(parsed.get("classes", [])[:6]) or "-"),
                        [make_evidence(
                            str(path), "DEX header and class table",
                            entry=name,
                            offset=0x60 if parsed.get("classes") else 0,
                            snippet=" ".join(parsed.get("classes", [])[:3])
                            or data[:8].decode("ascii", "replace"))],
                        category="android")
                else:
                    limitations.append(
                        "DEX {0} ka header/table parse nahi hua (synthetic ya "
                        "truncated ho sakta hai); classes/strings claim nahi kiye."
                        .format(name))
    except Exception as exc:
        limitations.append("DEX files read nahi hue: {0}".format(exc))
    details["dex"] = dex_info

    signature = _signature_info(path, names)
    details["signature"] = signature
    if signature["schemes"] or signature["fingerprints"]:
        evidence = [make_evidence(
            str(path), "APK signature entry/block",
            entry=(signature["v1_files"][0] if signature["v1_files"]
                   else "APK Signing Block"),
            snippet=", ".join(signature["schemes"]))]
        for cert in signature["certificates"][:4]:
            evidence.append(make_evidence(
                str(path), "X.509 certificate in signature",
                entry=signature["v1_files"][0] if signature["v1_files"] else "?",
                snippet="sha256=" + cert["sha256"][:32]))
        add_finding(
            report, "apk-signature", "APK signature scheme present", "info",
            "Schemes: {0}. Certificates: {1}.".format(
                ", ".join(signature["schemes"]) or "-",
                ", ".join(cert["subject"] for cert in signature["certificates"][:3])
                or "certificate subject not decoded"),
            evidence, category="android")
    else:
        limitations.append(
            "APK signature (v1/v2/v3) nahi mila; signing identity establish "
            "nahi hui.")
    if signature["schemes"] and not signature["certificates"]:
        limitations.append(
            "Signature block mila, lekin X.509 certificate subject decode nahi "
            "hua (cryptography missing ya non-PKCS7 format).")

    native_libs = details.get("native_libraries") or []
    if native_libs:
        add_finding(
            report, "apk-native-libs", "Native libraries bundled", "info",
            "{0} .so file(s): {1}".format(
                len(native_libs), ", ".join(native_libs[:10])),
            [make_evidence(str(path), "lib/ entry in APK",
                           entry=native_libs[0], snippet=native_libs[0])],
            category="android")
    if not facts.get("package"):
        limitations.append(
            "Manifest package nahi mila; component name resolution/advertised "
            "identity establish nahi hui.")
    if facts.get("target_sdk") in (None, ""):
        limitations.append(
            "targetSdk unknown hai; filtered components ka Android export "
            "default establish nahi hua.")
    for item in limitations[:20]:
        add_limitation(report, item)
    return report

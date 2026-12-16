"""Evidence and limitation model, adapted from REA (MIT, Copyright (c) 2026 morluto).

REA keeps every observation tied to a source location and keeps missing or
unobservable facts in a separate limitations list instead of guessing.  WAVE
uses the same rule: a finding without evidence is not emitted.
"""

import hashlib

RISKS = ("info", "low", "medium", "high")


def safe_snippet(value, limit=180):
    """Return one printable line for a raw string or bytes value."""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value[:limit])
        text = raw.decode("utf-8", "replace")
        if sum(1 for char in text if ord(char) < 32 and char not in "\r\n\t") > 2:
            text = " ".join("{0:02x}".format(byte) for byte in raw)
    else:
        text = str(value or "")
    text = " ".join(text.replace("\x00", " ").split())
    return text[:limit]


def make_evidence(file, detail, offset=None, entry=None, snippet=""):
    item = {"file": str(file), "detail": str(detail)}
    if offset is not None:
        item["offset"] = int(offset)
    if entry is not None:
        item["entry"] = str(entry)
    if snippet:
        item["snippet"] = safe_snippet(snippet)
    return item


def make_finding(fid, title, risk, detail, evidence, category="static"):
    risk = risk if risk in RISKS else "info"
    evidence = [item for item in (evidence or []) if isinstance(item, dict)]
    if not evidence:
        raise ValueError("finding {0!r} has no evidence".format(fid))
    for item in evidence:
        if not item.get("file") or not item.get("detail"):
            raise ValueError("finding {0!r} has incomplete evidence".format(fid))
    return {
        "id": str(fid), "title": str(title), "risk": risk,
        "category": category, "detail": str(detail), "evidence": evidence,
    }


def add_finding(report, fid, title, risk, detail, evidence, category="static"):
    finding = make_finding(fid, title, risk, detail, evidence, category)
    report.setdefault("findings", []).append(finding)
    return finding


def add_limitation(report, text):
    text = str(text or "").strip()
    if text and text not in report.setdefault("limitations", []):
        report["limitations"].append(text)


MALWARE_WARNING = (
    "Sample malware jaisa lag raha hai. WAVE ne file sirf padhi: "
    "sandbox me hi khola, chalaya nahi."
)


def finalize_report(report):
    """Every report gets findings and limitations keys, even when empty."""
    report.setdefault("schema", 1)
    report.setdefault("findings", [])
    report.setdefault("limitations", [])
    report.setdefault("warnings", [])
    high = [item for item in report["findings"]
            if item.get("risk") == "high"]
    packed = any("packer" in str(item.get("id")) for item in report["findings"])
    if (len(high) >= 2 or (packed and high)) and \
            MALWARE_WARNING not in report["warnings"]:
        report["warnings"].append(MALWARE_WARNING)
        if not any(item.get("id") == "malware-warning"
                   for item in report["findings"]):
            report["findings"].append(make_finding(
                "malware-warning", "Malware-like indicators", "high",
                MALWARE_WARNING, high[0].get("evidence"), "safety"))
    for finding in report["findings"]:
        if not finding.get("evidence"):
            finding["evidence"] = [make_evidence(
                report.get("target") or "?", "no source location")]
    return report


def render_findings_lines(report):
    lines = ["", "## Findings (evidence ke saath)"]
    findings = report.get("findings") or []
    if not findings:
        lines.append("- (koi evidence-based finding nahi mila)")
        return lines
    for finding in findings:
        lines.append("- [{0}] {1} ({2})".format(
            str(finding.get("risk", "info")).upper(),
            finding.get("title") or finding.get("id"),
            finding.get("id") or "-"))
        if finding.get("detail"):
            lines.append("  - Detail: {0}".format(finding["detail"]))
        for item in finding.get("evidence") or []:
            where = item.get("file") or "?"
            if item.get("entry") is not None:
                where += " :: {0}".format(item["entry"])
            if item.get("offset") is not None:
                where += " @ 0x{0:x}".format(int(item["offset"]))
            text = "  - Evidence: {0} - {1}".format(
                where, item.get("detail") or "")
            if item.get("snippet"):
                text += " | {0}".format(item["snippet"])
            lines.append(text)
    return lines


def render_limitations_lines(report):
    lines = ["", "## Limitations"]
    limitations = report.get("limitations") or []
    if not limitations:
        lines.append("- Koi jaani hui limitation nahi (poora static read hua).")
    for item in limitations:
        lines.append("- {0}".format(item))
    return lines


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()

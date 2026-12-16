"""Native binary readers ported from REA (MIT, Copyright (c) 2026 morluto).

REA sources adapted:
- src/domain/binaryTarget.ts, src/domain/binaryContainer.ts,
  src/domain/apple/machoContainer.ts (header magic, CPU identity, container
  width/endianness)
- src/native/pe/PeImportParser.ts (import/export directory walks)
- src/native/pe/PeCertificateParser.ts and
  src/domain/native/peCertificates.ts (WIN_CERTIFICATE entries and types)
- src/dotnet/ManagedTypeNames.ts, src/domain/managed/* (CLR metadata root,
  #~ table rows, Assembly/TypeDef names)
- src/native/elf/* (ELF header/section/symbol layout)

WAVE ports the static layout parsing.  Code is never executed.
"""

import hashlib
import math
import re
import struct

from .evidence import add_finding, add_limitation, make_evidence

PE_MACHINES = {0x14C: "x86", 0x8664: "x64", 0x1C0: "ARM", 0xAA64: "ARM64",
               0x200: "IA64"}
PE_CERT_TYPES = {1: "x509", 2: "pkcs7", 3: "reserved", 4: "ts_stack_signed"}
ELF_MACHINES = {3: "x86", 8: "MIPS", 20: "PowerPC", 40: "ARM", 62: "x86-64",
                183: "AArch64", 243: "RISC-V"}
MACHO_CPUS = {7: "x86", 0x01000007: "x86-64", 12: "ARM",
              0x0100000C: "ARM64", 18: "PowerPC", 0x01000012: "PowerPC64"}
PACKER_NAMES = (b"UPX0", b"UPX1", b"UPX!", b".aspack", b".themida",
                b".vmp0", b".vmp1", b"MPRESS1", b"PECompact", b".enigma1",
                b".packed")


def _cstring(handle, offset, limit=300):
    if offset is None or offset < 0:
        return ""
    handle.seek(offset)
    data = handle.read(limit)
    return data.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()


def rva_to_offset(rva, sections, size_headers):
    if rva is None or rva < 0:
        return None
    if rva < size_headers:
        return rva
    for section in sections:
        start = section["virtual_address"]
        span = max(section["virtual_size"], section["raw_size"])
        if start <= rva < start + span:
            return section["raw_pointer"] + (rva - start)
    return None


def _read_pe_exports(handle, rva, size, sections, size_headers):
    offset = rva_to_offset(rva, sections, size_headers)
    if offset is None:
        return {"dll": "", "names": []}
    handle.seek(offset)
    raw = handle.read(40)
    if len(raw) < 40:
        return {"dll": "", "names": []}
    fields = struct.unpack("<IIHHIIIIIII", raw)
    name_rva, num_funcs, num_names = fields[4], fields[6], fields[7]
    names_rva, ords_rva = fields[9], fields[10]
    dll = _cstring(handle, rva_to_offset(name_rva, sections, size_headers), 160)
    names = []
    names_off = rva_to_offset(names_rva, sections, size_headers)
    if names_off is not None:
        for index in range(min(num_names, 500)):
            handle.seek(names_off + index * 4)
            data = handle.read(4)
            if len(data) < 4:
                break
            name_off = rva_to_offset(struct.unpack("<I", data)[0],
                                     sections, size_headers)
            name = _cstring(handle, name_off, 200)
            if name:
                names.append(name)
    return {"dll": dll, "names": names, "count": num_funcs,
            "offset": offset}


def _coded_size(tag_bits, tables, rows_count):
    limit = 1 << (16 - tag_bits)
    biggest = 0
    for table in tables:
        if table < len(rows_count):
            biggest = max(biggest, rows_count[table])
    return 2 if biggest < limit else 4


def _table_row_size(table, rows_count, heap_sizes, string_size):
    idx = lambda n: 2 if n < 65536 else 4
    guid = 2 if heap_sizes & 2 == 0 else 4
    blob = 2 if heap_sizes & 4 == 0 else 4
    tables = {
        0: lambda: 2 + string_size + guid * 3,
        1: lambda: _coded_size(2, (0, 26, 35, 1), rows_count) + string_size * 2,
        2: lambda: 4 + string_size * 2 + _coded_size(2, (2, 1, 27), rows_count)
                    + idx(rows_count[4]) + idx(rows_count[6]),
        3: lambda: 4,
        4: lambda: 2 + string_size + blob,
        5: lambda: idx(rows_count[6]) + idx(rows_count[4]),
        6: lambda: 8 + string_size + blob + idx(rows_count[8]),
        7: lambda: idx(rows_count[8]) + blob,
        8: lambda: 4 + string_size,
        9: lambda: idx(rows_count[2]) + _coded_size(2, (2, 1, 27), rows_count),
        10: lambda: _coded_size(3, (2, 1, 26, 6, 27), rows_count)
                     + string_size + blob,
        11: lambda: 2 + _coded_size(2, (4, 8, 23), rows_count) + blob,
        12: lambda: _coded_size(5, (6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17,
                                    26, 27, 32, 35, 38, 39, 40, 42, 44, 43),
                                rows_count) + _coded_size(3, (6, 10, 0, 1, 2,
                                                              4, 8, 9, 14, 17,
                                                              20, 23, 26, 27,
                                                              32, 35, 38, 39,
                                                              40, 42, 44, 43),
                                                          rows_count) + blob,
        13: lambda: _coded_size(2, (4, 6), rows_count) + blob,
        14: lambda: 2 + _coded_size(2, (2, 6, 32), rows_count) + blob,
        15: lambda: 2 + 4 + idx(rows_count[2]),
        16: lambda: 4 + idx(rows_count[4]),
        17: lambda: blob,
        18: lambda: idx(rows_count[2]) + idx(rows_count[20]),
        19: lambda: idx(rows_count[20]),
        20: lambda: 2 + string_size + _coded_size(2, (2, 1, 27), rows_count),
        21: lambda: idx(rows_count[2]) + idx(rows_count[23]),
        22: lambda: idx(rows_count[23]),
        23: lambda: 2 + string_size + blob,
        24: lambda: 2 + idx(rows_count[6]) + _coded_size(1, (20, 23), rows_count),
        25: lambda: idx(rows_count[2])
                     + _coded_size(1, (6, 10), rows_count) * 2,
        26: lambda: string_size,
        27: lambda: blob,
        28: lambda: 2 + _coded_size(1, (4, 6), rows_count) + string_size
                     + idx(rows_count[26]),
        29: lambda: 4 + idx(rows_count[4]),
        30: lambda: 4 + idx(rows_count[4]),
        31: lambda: 4 + idx(rows_count[4]),
        32: lambda: 16 + blob + string_size * 2,
        33: lambda: 8 + 8 + 4,
        34: lambda: 8 + 8 + 4,
        35: lambda: 12 + 4 + blob + string_size * 2 + blob,
        36: lambda: 4 + idx(rows_count[35]),
        37: lambda: 4 + idx(rows_count[35]),
        38: lambda: 4 + string_size + blob,
        39: lambda: 8 + string_size * 2
                     + _coded_size(2, (38, 35, 39), rows_count),
        40: lambda: 8 + string_size
                     + _coded_size(2, (38, 35, 39), rows_count),
        41: lambda: idx(rows_count[2]) * 2,
        42: lambda: 4 + _coded_size(1, (2, 6), rows_count) + string_size,
        43: lambda: _coded_size(1, (6, 10), rows_count) + blob,
        44: lambda: idx(rows_count[42])
                     + _coded_size(2, (2, 1, 27), rows_count),
    }
    fn = tables.get(table)
    return fn() if fn else None


def _read_dotnet_metadata(data, meta_offset):
    result = {"present": False, "version": "", "streams": [],
              "assembly": {}, "typedefs": []}
    if meta_offset is None or meta_offset + 20 > len(data):
        return result
    if data[meta_offset:meta_offset + 4] != b"BSJB":
        return result
    result["present"] = True
    try:
        _sig, _maj, _min, _res, ver_len = struct.unpack_from(
            "<IHHII", data, meta_offset)
        version = data[meta_offset + 16:meta_offset + 16 + ver_len]
        result["version"] = version.split(b"\x00", 1)[0].decode(
            "ascii", "replace")
        pos = meta_offset + 16 + ver_len
        flags, stream_count = struct.unpack_from("<HH", data, pos)
        pos += 4
        streams = {}
        for _index in range(min(stream_count, 32)):
            if pos + 8 > len(data):
                break
            offset, size = struct.unpack_from("<II", data, pos)
            pos += 8
            end = data.find(b"\x00", pos, min(len(data), pos + 64))
            if end < 0:
                break
            name = data[pos:end].decode("ascii", "replace")
            pos = (end + 4) & ~3
            streams[name] = (offset, size)
            result["streams"].append({"name": name, "offset": offset,
                                      "size": size})
        strings_at = None
        if "#Strings" in streams:
            strings_at = meta_offset + streams["#Strings"][0]
        tables = streams.get("#~") or streams.get("#-")
        if strings_at is not None:
            def read_string(index):
                if index >= streams["#Strings"][1]:
                    return ""
                start = strings_at + index
                end = data.find(b"\x00", start, min(len(data), start + 512))
                if end < 0:
                    return ""
                return data[start:end].decode("utf-8", "replace")
        else:
            read_string = lambda _index: ""
        if tables and strings_at is not None:
            at = meta_offset + tables[0]
            if at + 24 <= len(data):
                heap_sizes = data[at + 6]
                valid = struct.unpack_from("<Q", data, at + 8)[0]
                pos = at + 24
                rows_count = [0] * 64
                for table in range(64):
                    if valid & (1 << table):
                        if pos + 4 > len(data):
                            break
                        rows_count[table] = struct.unpack_from(
                            "<I", data, pos)[0]
                        pos += 4
                string_size = 4 if heap_sizes & 1 else 2
                for table in range(64):
                    count = rows_count[table]
                    if not count:
                        continue
                    row_size = _table_row_size(table, rows_count, heap_sizes,
                                               string_size)
                    if row_size is None:
                        break
                    if table == 32:
                        base = pos
                        hash_alg, vmaj, vmin, build, rev, flags = \
                            struct.unpack_from("<IHHHHI", data, base)
                        name_idx = struct.unpack_from(
                            "<{0}".format("H" if string_size == 2 else "I"),
                            data, base + 16 + (2 if heap_sizes & 4 == 0 else 4))[0]
                        result["assembly"] = {
                            "name": read_string(name_idx),
                            "version": "{0}.{1}.{2}.{3}".format(
                                vmaj, vmin, build, rev),
                            "flags": flags,
                        }
                    if table == 2:
                        for row in range(min(count, 300)):
                            base = pos + row * row_size
                            flags = struct.unpack_from("<I", data, base)[0]
                            name_idx = struct.unpack_from(
                                "<{0}".format("H" if string_size == 2 else "I"),
                                data, base + 4)[0]
                            ns_idx = struct.unpack_from(
                                "<{0}".format("H" if string_size == 2 else "I"),
                                data, base + 4 + string_size)[0]
                            result["typedefs"].append({
                                "namespace": read_string(ns_idx),
                                "name": read_string(name_idx),
                                "flags": flags,
                            })
                    pos += count * row_size
    except Exception as exc:
        result["error"] = str(exc)
    return result


def _read_pe_certificates(path, security_offset, security_size):
    result = {"entries": [], "certificates": []}
    if not security_offset or not security_size:
        return result
    try:
        with open(path, "rb") as handle:
            handle.seek(security_offset)
            table = handle.read(min(security_size, 8 * 1024 * 1024))
    except OSError:
        return result
    at = 0
    while at + 8 <= len(table) and len(result["entries"]) < 64:
        length, revision, cert_type = struct.unpack_from("<IHH", table, at)
        if length < 8 or at + length > len(table):
            break
        payload = table[at + 8:at + length]
        type_name = PE_CERT_TYPES.get(cert_type, "unknown")
        entry = {"offset": security_offset + at, "length": length,
                 "revision": revision, "type": type_name,
                 "payload_sha256": hashlib.sha256(payload).hexdigest()}
        result["entries"].append(entry)
        if payload[:1] == b"\x30":
            try:
                from cryptography import x509
                from cryptography.hazmat.primitives.serialization import pkcs7
                certs = []
                if type_name == "pkcs7":
                    certs = pkcs7.load_der_pkcs7_certificates(payload)
                else:
                    certs = [x509.load_der_x509_certificate(payload)]
                for cert in certs[:8]:
                    result["certificates"].append({
                        "subject": cert.subject.rfc4514_string()[:240],
                        "issuer": cert.issuer.rfc4514_string()[:240],
                        "serial": format(cert.serial_number, "x")[:80],
                        "not_before": str(cert.not_valid_before_utc)[:32],
                        "not_after": str(cert.not_valid_after_utc)[:32],
                    })
            except Exception:
                pass
        at = (at + length + 7) & ~7
    return result


def inspect_pe_extras(path, raw, sections, directories, size_headers,
                      entry_point, imports_count):
    """Read exports, CLR metadata, Authenticode table and packer hints."""
    extras = {"exports": {"dll": "", "names": []}, "dotnet": None,
              "certificates": {"entries": [], "certificates": []},
              "packer_hints": [], "entropy": []}
    with open(path, "rb") as handle:
        export_rva, export_size = directories.get(0, (0, 0))
        if export_rva:
            extras["exports"] = _read_pe_exports(
                handle, export_rva, export_size, sections, size_headers)
        com_rva, com_size = directories.get(14, (0, 0))
        if com_rva:
            com_off = rva_to_offset(com_rva, sections, size_headers)
            meta_rva = meta_size = 0
            if com_off is not None:
                handle.seek(com_off)
                com = handle.read(72)
                if len(com) >= 16:
                    meta_rva, meta_size = struct.unpack_from("<II", com, 8)
            meta_off = rva_to_offset(meta_rva, sections, size_headers) \
                if meta_rva else None
            dotnet = _read_dotnet_metadata(raw, meta_off)
            dotnet["com_offset"] = com_off
            dotnet["metadata_offset"] = meta_off
            dotnet["metadata_rva"] = meta_rva
            extras["dotnet"] = dotnet
    security_off, security_size = directories.get(4, (0, 0))
    extras["certificates"] = _read_pe_certificates(
        path, security_off, security_size)
    for section in sections:
        blob = raw[section["raw_pointer"]:
                   section["raw_pointer"] + min(section["raw_size"], 2 * 1024 * 1024)]
        if not blob:
            continue
        counts = [0] * 256
        for byte in blob:
            counts[byte] += 1
        entropy = 0.0
        total = len(blob)
        for count in counts:
            if count:
                p = count / float(total)
                entropy -= p * math.log(p, 2)
        extras["entropy"].append({"section": section["name"],
                                  "entropy": round(entropy, 3),
                                  "offset": section["raw_pointer"]})
        if entropy >= 7.2 and section["raw_size"] >= 512:
            extras["packer_hints"].append({
                "kind": "high-entropy section",
                "detail": "{0} entropy {1:.2f} (packed/encrypted data likely)"
                          .format(section["name"], entropy),
                "offset": section["raw_pointer"], "snippet": section["name"]})
    for name in PACKER_NAMES:
        pos = raw.find(name)
        if pos >= 0:
            extras["packer_hints"].append({
                "kind": "packer marker", "offset": pos,
                "detail": "marker {0!r} found".format(
                    name.decode("ascii", "replace")),
                "snippet": name.decode("ascii", "replace")})
    exec_ranges = [s for s in sections if s["characteristics"] & 0x20000000]
    in_exec = any(s["virtual_address"] <= entry_point <
                  s["virtual_address"] + max(s["virtual_size"], s["raw_size"])
                  for s in exec_ranges)
    if exec_ranges and entry_point and not in_exec:
        extras["packer_hints"].append({
            "kind": "entry point outside executable section",
            "offset": entry_point,
            "detail": "entry RVA 0x{0:x} is outside every executable section"
                      .format(entry_point), "snippet": hex(entry_point)})
    if imports_count == 0:
        extras["packer_hints"].append({
            "kind": "no static imports", "offset": 0,
            "detail": "import directory is empty (packed or delay-loaded)",
            "snippet": "imports=0"})
    return extras


def enrich_pe(report, path, raw, extras):
    details = report.setdefault("details", {})
    details["exports"] = extras.get("exports") or {"dll": "", "names": []}
    details["dotnet"] = extras.get("dotnet")
    details["certificates"] = extras.get("certificates") or {}
    details["packer_hints"] = extras.get("packer_hints") or []
    details["section_entropy"] = extras.get("entropy") or []
    if details["exports"].get("names"):
        names = details["exports"]["names"]
        add_finding(
            report, "pe-exports", "PE exports", "info",
            "{0} export(s) from {1}: {2}".format(
                len(names), details["exports"].get("dll") or "?",
                ", ".join(names[:10])),
            [make_evidence(str(path), "export directory entry",
                           offset=details["exports"].get("offset"),
                           snippet=", ".join(names[:4]))],
            category="pe")
    dotnet = extras.get("dotnet") or {}
    if dotnet.get("present"):
        assembly = dotnet.get("assembly") or {}
        typedefs = dotnet.get("typedefs") or []
        details["framework"] = ".NET (managed assembly)"
        names = [item["name"] for item in typedefs if item.get("name")]
        add_finding(
            report, "pe-dotnet", ".NET metadata", "info",
            "Assembly {0} {1}; {2} type definition(s): {3}".format(
                assembly.get("name") or "-", assembly.get("version") or "-",
                len(typedefs), ", ".join(names[:10]) or "-"),
            [make_evidence(str(path), "CLR metadata root BSJB",
                           offset=dotnet.get("metadata_offset"),
                           snippet="BSJB " + (dotnet.get("version") or ""))],
            category="pe")
        if not assembly.get("name") and not typedefs:
            add_limitation(
                report, ".NET CLR directory mila lekin metadata tables padhi "
                "nahi gayi; assembly/class names claim nahi kiye.")
    certs = extras.get("certificates") or {}
    if certs.get("entries"):
        entries = certs["entries"]
        evidence = [make_evidence(
            str(path), "WIN_CERTIFICATE entry",
            offset=entry.get("offset"),
            snippet="type={0} length={1}".format(
                entry.get("type"), entry.get("length")))
            for entry in entries[:4]]
        add_finding(
            report, "pe-signature", "Authenticode certificate table", "info",
            "{0} certificate entr(y/ies); {1} X.509 certificate(s); status: {2}"
            .format(len(entries), len(certs.get("certificates") or []),
                    details.get("signature") or "-"),
            evidence, category="pe")
        if not certs.get("certificates"):
            add_limitation(
                report, "Certificate table mila lekin X.509 subject decode "
                "nahi hua (cryptography missing ya non-X.509 blob).")
    elif str(details.get("signature") or "").startswith("No"):
        add_limitation(
            report, "Authenticode signature nahi mila; publisher identity "
            "establish nahi hui.")
    for hint in (extras.get("packer_hints") or [])[:10]:
        add_finding(
            report, "pe-packer-{0}".format(hint["kind"].replace(" ", "-")),
            "Packer hint: {0}".format(hint["kind"]), "medium",
            hint["detail"],
            [make_evidence(str(path), "PE header/section heuristic",
                           offset=hint.get("offset"),
                           snippet=hint.get("snippet") or hint["kind"])],
            category="pe")
    if extras.get("packer_hints"):
        add_limitation(
            report, "PE packed/obfuscated lagti hai; static imports, exports "
            "aur strings adhoore ho sakte hain. Code unpack nahi kiya gaya.")
    if details.get("urls") or details.get("imports"):
        add_finding(
            report, "pe-imports", "PE imports", "info",
            "{0} DLL(s), {1} import table entr(y/ies).".format(
                len(details.get("dlls") or []),
                sum(len(v) for v in (details.get("imports") or {}).values())),
            [make_evidence(
                str(path), "import directory / DLL names",
                snippet=", ".join((details.get("dlls") or [])[:6]))],
            category="pe")
    return report


# ----------------------------------------------------------------- ELF
def _elf_sections(data, endian, bits):
    if bits == 1:
        shoff, = struct.unpack_from(endian + "I", data, 32)
        shentsize, shnum, shstrndx = struct.unpack_from(endian + "HHH", data, 46)
        fmt = endian + "IIIIIIIIII"
    else:
        shoff, = struct.unpack_from(endian + "Q", data, 40)
        shentsize, shnum, shstrndx = struct.unpack_from(endian + "HHH", data, 58)
        fmt = endian + "IIQQQQIIQQ"
    sections = []
    if not shoff or not shnum or shoff >= len(data):
        return sections, []
    header_size = struct.calcsize(fmt)
    for index in range(min(shnum, 2000)):
        at = shoff + index * shentsize
        if at + header_size > len(data):
            break
        fields = struct.unpack_from(fmt, data, at)
        sections.append({
            "index": index, "name_offset": fields[0], "type": fields[1],
            "flags": fields[2], "address": fields[3], "offset": fields[4],
            "size": fields[5], "link": fields[6], "info": fields[7],
            "align": fields[8], "entsize": fields[9], "header_offset": at,
            "name": "",
        })
    if 0 <= shstrndx < len(sections):
        strtab = sections[shstrndx]
        start = strtab["offset"]
        end = min(len(data), start + strtab["size"])
        for section in sections:
            pos = start + section["name_offset"]
            if start <= pos < end:
                null = data.find(b"\x00", pos, end)
                section["name"] = data[pos:null if null >= 0 else end].decode(
                    "ascii", "replace")
    return sections, []


def _elf_symbols(data, endian, bits, sections):
    symbols = []
    for section in sections:
        if section["type"] not in (2, 11):
            continue
        link = section["link"]
        if not (0 <= link < len(sections)):
            continue
        strtab = sections[link]
        name_start = strtab["offset"]
        name_end = min(len(data), name_start + strtab["size"])
        entry_size = section["entsize"] or (16 if bits == 1 else 24)
        count = min(section["size"] // entry_size if entry_size else 0, 3000)
        for index in range(count):
            at = section["offset"] + index * entry_size
            if at + entry_size > len(data):
                break
            if bits == 1:
                name_idx, value, size, info, other, shndx = struct.unpack_from(
                    endian + "IIIBBH", data, at)
            else:
                name_idx, info, other, shndx, value, size = struct.unpack_from(
                    endian + "IBBHQQ", data, at)
            name = ""
            pos = name_start + name_idx
            if name_start <= pos < name_end:
                null = data.find(b"\x00", pos, min(name_end, pos + 300))
                name = data[pos:null if null >= 0 else name_end].decode(
                    "ascii", "replace")
            if name:
                symbols.append({"name": name, "value": value, "size": size,
                                "section": shndx, "table": section["name"],
                                "offset": at})
            if len(symbols) >= 200:
                break
        if len(symbols) >= 200:
            break
    return symbols


def inspect_elf(path):
    """Static ELF reader: header, sections, symbols and strings."""
    path = PathLike(path)
    data = path.read_bytes()[:16 * 1024 * 1024]
    if len(data) < 52 or data[:4] != b"\x7fELF":
        raise ValueError("ELF header nahi mila")
    bits = 1 if data[4] == 1 else 2
    endian = "<" if data[5] == 1 else ">"
    if bits == 1:
        e_type, e_machine, _ver, e_entry, e_phoff, e_shoff, e_flags = \
            struct.unpack_from(endian + "HHIIIII", data, 16)
        ehsize, phentsize, phnum, shentsize, shnum, shstrndx = \
            struct.unpack_from(endian + "HHHHHH", data, 40)
    else:
        e_type, e_machine, _ver, e_entry, e_phoff, e_shoff, e_flags = \
            struct.unpack_from(endian + "HHIQQQI", data, 16)
        ehsize, phentsize, phnum, shentsize, shnum, shstrndx = \
            struct.unpack_from(endian + "HHHHHH", data, 52)
    sections, _ = _elf_sections(data, endian, bits)
    symbols = _elf_symbols(data, endian, bits, sections)
    strings = []
    for match in re.finditer(rb"[\x20-\x7e]{4,}", data[:8 * 1024 * 1024]):
        text = match.group(0).decode("ascii", "replace").strip()
        if text and text not in strings:
            strings.append(text)
        if len(strings) >= 80:
            break
    arch = ELF_MACHINES.get(e_machine, "machine {0}".format(e_machine))
    etype = {1: "relocatable", 2: "executable", 3: "shared object/PIE",
             4: "core"}.get(e_type, str(e_type))
    name = path.stem
    report = {
        "schema": 1, "kind": "elf", "format": "elf", "target": str(path),
        "app_name": name, "analysed_at": _now(), "summary":
            "{0}: {1} ELF, {2}, {3}-bit, {4} section(s), {5} symbol(s).".format(
                path.name, etype, arch, 64 if bits == 2 else 32,
                len(sections), len(symbols)),
        "screens": [], "libraries": [s["name"] for s in sections
                                     if s["name"]][:20],
        "build": "ELF {0} ({1}); static header/section/symbol read.".format(
            etype, arch),
        "features": ["{0} section(s)".format(len(sections)),
                     "{0} symbol(s)".format(len(symbols))],
        "details": {
            "file": str(path), "size": path.stat().st_size,
            "bits": 64 if bits == 2 else 32, "endian": endian,
            "type": etype, "machine": arch, "entry": e_entry,
            "sections": [{k: s[k] for k in ("name", "type", "offset",
                                            "size", "address", "flags")}
                         for s in sections[:200]],
            "symbols": symbols[:200], "strings_sample": strings[:60],
            "dynamic": False,
        },
        "warnings": [], "plan": {}, "safety": "",
    }
    evidence = [make_evidence(str(path), "ELF header magic", offset=0,
                              snippet="7f 45 4c 46")]
    add_finding(
        report, "elf-header", "ELF header", "info",
        "ELF {0}, {1}-bit, {2} endian, {3}, entry 0x{4:x}.".format(
            etype, 64 if bits == 2 else 32,
            "little" if endian == "<" else "big", arch, e_entry),
        evidence, category="native")
    if sections:
        add_finding(
            report, "elf-sections", "ELF sections", "info",
            "{0} section(s): {1}".format(
                len(sections), ", ".join(s["name"] for s in sections[:12] if s["name"])),
            [make_evidence(str(path), "section header table",
                           offset=sections[0]["header_offset"],
                           snippet=sections[0]["name"] or "section 0")],
            category="native")
    else:
        add_limitation(report, "ELF section headers nahi mile (stripped ya "
                               "truncated); section names claim nahi kiye.")
    if symbols:
        add_finding(
            report, "elf-symbols", "ELF symbols", "info",
            "{0} symbol(s): {1}".format(
                len(symbols), ", ".join(s["name"] for s in symbols[:12])),
            [make_evidence(str(path), "symbol table entry",
                           offset=symbols[0]["offset"],
                           snippet=symbols[0]["name"])],
            category="native")
    else:
        add_limitation(report, "ELF me symbol table nahi mili (stripped); "
                               "symbol names claim nahi kiye.")
    add_finding(
        report, "elf-strings", "ASCII strings sample", "info",
        "{0} printable string(s) found in first 8 MiB; sample: {1}".format(
            len(strings), ", ".join(strings[:5]) or "-"),
        [make_evidence(str(path), "ASCII string scan", offset=0,
                       snippet=strings[0] if strings else "(none)")],
        category="native")
    add_limitation(report, "ELF static read hai; packer/obfuscation aur "
                           "runtime behaviour verify nahi hua. Strings scan "
                           "first 8 MiB tak bounded hai.")
    return report


# -------------------------------------------------------------- Mach-O
def _macho_strings(data):
    strings = []
    for match in re.finditer(rb"[\x20-\x7e]{4,}", data[:8 * 1024 * 1024]):
        text = match.group(0).decode("ascii", "replace").strip()
        if text and text not in strings:
            strings.append(text)
        if len(strings) >= 80:
            break
    return strings


def _parse_macho_slice(data, base=0):
    if base + 28 > len(data):
        raise ValueError("Mach-O header adhoora hai")
    raw_magic = struct.unpack_from(">I", data, base)[0]
    if raw_magic in (0xFEEDFACE, 0xFEEDFACF):
        endian = ">"
    elif raw_magic in (0xCEFAEDFE, 0xCFFAEDFE):
        endian = "<"
    else:
        raise ValueError("Mach-O magic nahi mila")
    magic = struct.unpack_from(endian + "I", data, base)[0]
    if magic not in (0xFEEDFACE, 0xFEEDFACF):
        raise ValueError("Mach-O magic nahi mila")
    wide = magic == 0xFEEDFACF
    if wide:
        cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, _res = \
            struct.unpack_from(endian + "IIIIIII", data, base + 4)
        pos = base + 32
    else:
        cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags = \
            struct.unpack_from(endian + "IIIIII", data, base + 4)
        pos = base + 28
    segments, sections, symbols = [], [], []
    for _index in range(min(ncmds, 512)):
        if pos + 8 > len(data):
            break
        cmd, cmdsize = struct.unpack_from(endian + "II", data, pos)
        if cmdsize < 8 or pos + cmdsize > len(data):
            break
        if cmd in (0x1, 0x19):
            if cmd == 0x19 and pos + 72 <= len(data):
                segname, vmaddr, vmsize, fileoff, filesize, maxprot, initprot, \
                    nsects, sflags = struct.unpack_from(
                        endian + "16sQQQQIIII", data, pos + 8)
                cursor = pos + 72
                section_size = 80
            elif cmd == 0x1 and pos + 56 <= len(data):
                segname, vmaddr, vmsize, fileoff, filesize, maxprot, initprot, \
                    nsects, sflags = struct.unpack_from(
                        endian + "16sIIIIIIII", data, pos + 8)
                cursor = pos + 56
                section_size = 68
            else:
                break
            segments.append({
                "name": segname.split(b"\x00", 1)[0].decode("ascii", "replace"),
                "vmaddr": vmaddr, "vmsize": vmsize, "fileoff": fileoff,
                "filesize": filesize, "initprot": initprot,
                "nsects": nsects, "offset": pos,
            })
            for _section in range(min(nsects, 256)):
                at = cursor
                if at + section_size > len(data):
                    break
                sectname = data[at:at + 16].split(b"\x00", 1)[0].decode(
                    "ascii", "replace")
                if cmd == 0x19:
                    addr, size, offset = struct.unpack_from(
                        endian + "QQI", data, at + 32)
                else:
                    addr, size, offset = struct.unpack_from(
                        endian + "III", data, at + 32)
                sections.append({"name": sectname, "address": addr,
                                 "size": size, "offset": offset,
                                 "segname": segname.split(b"\x00", 1)[0].decode(
                                     "ascii", "replace"),
                                 "header_offset": at})
                cursor += section_size
        elif cmd == 0x2 and pos + 24 <= len(data):
            symoff, nsyms, stroff, strsize = struct.unpack_from(
                endian + "IIII", data, pos + 8)
            entry_size = 16 if wide else 12
            for index in range(min(nsyms, 3000)):
                at = symoff + index * entry_size
                if at + entry_size > len(data):
                    break
                n_strx = struct.unpack_from(endian + "I", data, at)[0]
                name_pos = stroff + n_strx
                if stroff <= name_pos < min(len(data), stroff + strsize):
                    null = data.find(b"\x00", name_pos,
                                     min(len(data), name_pos + 300))
                    name = data[name_pos:null if null >= 0 else name_pos + 300
                                ].decode("ascii", "replace")
                    if name:
                        symbols.append({"name": name, "offset": at})
                if len(symbols) >= 200:
                    break
        pos += cmdsize
    return {
        "bits": 64 if wide else 32, "endian": endian,
        "cputype": cputype, "cpusubtype": cpusubtype, "filetype": filetype,
        "ncmds": ncmds, "flags": flags, "segments": segments,
        "sections": sections, "symbols": symbols,
    }


def inspect_macho(path):
    """Static Mach-O reader (thin or universal): header, segments, symbols."""
    path = PathLike(path)
    data = path.read_bytes()[:16 * 1024 * 1024]
    if len(data) < 8:
        raise ValueError("Mach-O header adhoora hai")
    magic = struct.unpack_from(">I", data, 0)[0]
    fat = magic in (0xCAFEBABE, 0xCAFEBABF, 0xBEBAFECA, 0xBFBAFECA)
    slices = []
    if fat:
        wide_fat = magic in (0xCAFEBABF, 0xBFBAFECA)
        nfat = struct.unpack_from(">I", data, 4)[0]
        pos = 8
        for index in range(min(nfat, 16)):
            if wide_fat:
                if pos + 32 > len(data):
                    break
                cpu, sub, offset, size, align, _res = struct.unpack_from(
                    ">IIQQII", data, pos)
                pos += 32
            else:
                if pos + 20 > len(data):
                    break
                cpu, sub, offset, size, align = struct.unpack_from(
                    ">IIIII", data, pos)
                pos += 20
            slices.append({"index": index, "cputype": cpu, "cpusubtype": sub,
                           "offset": offset, "size": size, "align": align})
        selected = next((item for item in slices if item["size"] > 0), None)
        if selected is None:
            raise ValueError("Mach-O universal slice nahi mili")
        parsed = _parse_macho_slice(data, selected["offset"])
    else:
        parsed = _parse_macho_slice(data, 0)
    strings = _macho_strings(data)
    arch = MACHO_CPUS.get(parsed["cputype"],
                          "cpu 0x{0:x}".format(parsed["cputype"]))
    name = path.stem
    report = {
        "schema": 1, "kind": "macho", "format": "macho",
        "target": str(path), "app_name": name, "analysed_at": _now(),
        "summary": "{0}: Mach-O {1}, {2}-bit, {3}, {4} segment(s), "
                   "{5} section(s), {6} symbol(s).".format(
                       path.name, "universal" if fat else "thin",
                       64 if parsed["bits"] == 64 else 32, arch,
                       len(parsed["segments"]), len(parsed["sections"]),
                       len(parsed["symbols"])),
        "screens": [],
        "libraries": [s["name"] for s in parsed["segments"]][:20],
        "build": "Mach-O {0} ({1}); static header/load-command read.".format(
            "universal" if fat else "thin", arch),
        "features": ["{0} segment(s)".format(len(parsed["segments"])),
                     "{0} section(s)".format(len(parsed["sections"])),
                     "{0} symbol(s)".format(len(parsed["symbols"]))],
        "details": {
            "file": str(path), "size": path.stat().st_size,
            "universal": fat, "slices": slices,
            "bits": parsed["bits"], "endian": parsed["endian"],
            "machine": arch, "filetype": parsed["filetype"],
            "segments": parsed["segments"], "sections": parsed["sections"],
            "symbols": parsed["symbols"], "strings_sample": strings[:60],
        },
        "warnings": [], "plan": {}, "safety": "",
    }
    add_finding(
        report, "macho-header", "Mach-O header", "info",
        "Mach-O {0}, {1}-bit, {2}, {3} segment(s), {4} section(s).".format(
            "universal" if fat else "thin",
            64 if parsed["bits"] == 64 else 32, arch,
            len(parsed["segments"]), len(parsed["sections"])),
        [make_evidence(str(path), "Mach-O magic", offset=0,
                       snippet="0x{0:08x}".format(magic))],
        category="native")
    if parsed["sections"]:
        add_finding(
            report, "macho-sections", "Mach-O sections", "info",
            ", ".join(s["name"] for s in parsed["sections"][:12]),
            [make_evidence(str(path), "section record in load command",
                           offset=parsed["sections"][0]["header_offset"],
                           snippet=parsed["sections"][0]["name"])],
            category="native")
    else:
        add_limitation(report, "Mach-O section records nahi mile.")
    if parsed["symbols"]:
        add_finding(
            report, "macho-symbols", "Mach-O symbols", "info",
            "{0} symbol(s): {1}".format(
                len(parsed["symbols"]),
                ", ".join(s["name"] for s in parsed["symbols"][:12])),
            [make_evidence(str(path), "LC_SYMTAB entry",
                           offset=parsed["symbols"][0]["offset"],
                           snippet=parsed["symbols"][0]["name"])],
            category="native")
    else:
        add_limitation(report, "Mach-O symbol table nahi mili (stripped); "
                               "symbol names claim nahi kiye.")
    add_finding(
        report, "macho-strings", "ASCII strings sample", "info",
        "{0} printable string(s); sample: {1}".format(
            len(strings), ", ".join(strings[:5]) or "-"),
        [make_evidence(str(path), "ASCII string scan", offset=0,
                       snippet=strings[0] if strings else "(none)")],
        category="native")
    if fat:
        add_limitation(report, "Universal Mach-O me sirf pehli slice parse hui; "
                               "baaki slices ka detail nahi.")
    add_limitation(report, "Mach-O static read hai; encrypted/obfuscated code "
                           "aur runtime behaviour verify nahi hua.")
    return report


def _now():
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S")


def PathLike(path):
    from pathlib import Path
    return Path(path)

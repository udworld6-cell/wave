"""OSINT public-record helpers for WAVE (Phase 14).

Only public sources and public endpoints. No paid API, no key, no package:
WHOIS (port 43), DNS (small UDP client), HTTP headers, SSL certificate,
robots.txt, sitemap.xml and page title/meta.

Safety in code:
- personal contact queries (phone, home address, personal email), leaked or
  breached data, pastebin dumps, private profiles and login-only data are
  refused with a clear "public sources only" line.
- localhost and private network targets are refused (public targets only).
- WHOIS output keeps registrar, dates, name servers, status and public
  organisation/country; it drops e-mail, phone, fax and street lines.
"""

import ipaddress
import re
import socket
import ssl
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from . import config

PUBLIC_ONLY = "public sources only"

REFUSALS = (
    (
        r"\b(leaked|leak|leaks|pastebin|breach|breached|combolist|"
        r"stealer\s+logs?|dark\s*web|crack|cracked|cracking|bypass|"
        r"hack|hacked|hacking|passwords?)\b",
        "leaked/breached data, dumps, cracking ya passwords",
    ),
    (
        r"\bdata\s+dump\b|\bdump(ed|s)?\b",
        "leaked/breached data ya data dump",
    ),
    (
        r"\bprivate\s+(profile|account|instagram|facebook|data|info)\b|"
        r"\bbehind\s+login\b|\blogin\s+(ke\s+peeche|required|only)\b|"
        r"\bsign[-\s]?in\s+(data|only|required)\b|\bnon[-\s]?public\b|"
        r"\bhidden\s+profile\b",
        "private profile ya login ke peeche ka data",
    ),
    (
        r"\b(phone|mobile|whatsapp|contact)\s+(number|no\.?|details?)\b|"
        r"\b(home|residential|house|personal)\s+address\b|"
        r"\bpersonal\s+email\b|\bemail\s+address\b|"
        r"\bcontact\s+(details|info|information)\b|"
        r"\bdate\s+of\s+birth\b|\bbirthday\b|\baadhaar\b|\baadhar\b|"
        r"\bpan\s+number\b|\bpassport\s+number\b|"
        r"\b(phone|mobile|address|email|number)\s+of\b|"
        r"\bdoxx?(ing|ed)?\b",
        "personal contact details / doxxing (phone, address, email)",
    ),
    (
        r"[\w.+-]+@[\w-]+\.[\w.-]+|\+?\d{10,}|\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b",
        "personal contact details (email/phone)",
    ),
)
REFUSALS = tuple((re.compile(pattern, re.I), reason) for pattern, reason in REFUSALS)

SECURITY_HEADERS = (
    "strict-transport-security", "content-security-policy", "x-frame-options",
    "x-content-type-options", "referrer-policy", "permissions-policy",
)

QTYPES = {
    "A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "MX": 15, "TXT": 16, "AAAA": 28,
}
TYPE_NAMES = {value: key for key, value in QTYPES.items()}
DNS_SERVERS = ("1.1.1.1", "8.8.8.8")


class OsintError(Exception):
    """Clean OSINT problem with one fix line."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _say(text=""):
    from . import console
    console.say(text)


def _timeout(value=None):
    try:
        return float(value or getattr(config, "OSINT_TIMEOUT", 8))
    except (TypeError, ValueError):
        return 8.0


# ------------------------------------------------------------------ safety
def refusal_reason(text):
    """Return why this request is not public-only, or None when allowed."""
    lowered = " ".join(str(text or "").lower().split())
    if not lowered:
        return None
    for pattern, reason in REFUSALS:
        if pattern.search(lowered):
            return reason
    return None


def check_public_request(text):
    reason = refusal_reason(text)
    if reason:
        raise OsintError(
            "Nahi, UD sir. WAVE sirf public sources use karta hai "
            "({0}). Mane: {1}.".format(PUBLIC_ONLY, reason),
            fix="Sirf public domain, URL ya public topic do.")


def _ensure_public_host(host):
    value = (host or "").strip().strip("[]").lower().rstrip(".")
    if not value or value == "localhost" or value.endswith(
            (".local", ".internal", ".localhost", ".home", ".lan")):
        raise OsintError(
            "Sirf public domain ya URL. Localhost aur private network band "
            "hai, UD sir.",
            fix="example.com jaisa public domain do.")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return value
    if (address.is_private or address.is_loopback or address.is_link_local
            or address.is_multicast or address.is_reserved
            or address.is_unspecified):
        raise OsintError(
            "Sirf public IP chalega. Private ya localhost address band hai, "
            "UD sir.",
            fix="Public domain ya public IP do.")
    return value


DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def normalise_domain(text):
    raw = str(text or "").strip().strip("'\"")
    if not raw:
        raise OsintError(
            "Domain do, UD sir.",
            fix="osint whois example.com")
    check_public_request(raw)
    if "://" in raw:
        parsed = urllib.parse.urlsplit(raw)
        host = parsed.hostname or ""
    else:
        host = raw.split("/")[0].split("?")[0]
        if host.count(":") == 1 and "." in host:
            host = host.split(":")[0]
    host = _ensure_public_host(host)
    if not DOMAIN_RE.match(host):
        raise OsintError(
            "Ye domain theek nahi lagta: {0}".format(raw[:80]),
            fix="osint whois example.com")
    return host


def normalise_url(text):
    raw = str(text or "").strip().strip("'\"")
    if not raw:
        raise OsintError(
            "URL do, UD sir.",
            fix="osint headers https://example.com")
    check_public_request(raw)
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise OsintError(
            "Sirf http ya https URL chalega, UD sir.",
            fix="osint headers https://example.com")
    if not parsed.hostname:
        raise OsintError(
            "URL me domain nahi mila: {0}".format(raw[:80]),
            fix="osint headers https://example.com")
    _ensure_public_host(parsed.hostname)
    return raw


# ------------------------------------------------------------------- WHOIS
def parse_whois(text):
    """Pick public record fields. Never keep e-mail, phone or street."""
    fields = {
        "registrar": "", "created": "", "updated": "", "expires": "",
        "name_servers": [], "statuses": [], "registrant_org": "",
        "country": "",
    }
    skip_words = ("email", "e-mail", "phone", "fax", "address", "street",
                  "name", "contact")
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line[0] in "%#":
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = " ".join(key.strip().lower().split())
        value = " ".join(value.strip().split())
        if not value:
            continue
        if (any(word in key for word in skip_words)
                and "name server" not in key and "nameserver" not in key):
            continue
        if key in ("registrar", "sponsoring registrar", "registrar name",
                   "registrar organization"):
            if not fields["registrar"]:
                fields["registrar"] = value
        elif key in ("creation date", "created", "created on", "registered on",
                     "registration date", "domain record created",
                     "domain registration date"):
            if not fields["created"]:
                fields["created"] = value
        elif key in ("updated date", "last updated", "changed", "last changed",
                     "domain record last updated"):
            if not fields["updated"]:
                fields["updated"] = value
        elif key in ("registry expiry date", "registrar registration expiration date",
                     "expiration date", "expires", "expiry date", "expire",
                     "paid-till"):
            if not fields["expires"]:
                fields["expires"] = value
        elif key in ("name server", "nameserver", "nserver", "name servers"):
            parts = value.lower().split()
            host = next((part for part in parts
                         if "." in part and not part.startswith("(")), "")
            host = host.strip(".,;")
            if host and host not in fields["name_servers"]:
                fields["name_servers"].append(host)
        elif key in ("domain status", "status", "statuses"):
            code = value.split()[0].strip(".,;")
            if code and code.upper() not in fields["statuses"]:
                fields["statuses"].append(code.upper())
        elif key in ("registrant organization", "registrant org", "org",
                     "organisation", "organization"):
            if not fields["registrant_org"]:
                fields["registrant_org"] = value
        elif key in ("registrant country", "country"):
            if not fields["country"]:
                fields["country"] = value
    return fields


def _whois_query(server, domain, timeout=None):
    wait = _timeout(timeout)
    try:
        sock = socket.create_connection((server, 43), timeout=wait)
    except OSError as exc:
        raise OsintError(
            "WHOIS server {0} se baat nahi ho payi: {1}".format(server, exc),
            fix="Internet check karo, phir dobara try karo.")
    chunks = []
    size = 0
    try:
        sock.sendall((domain + "\r\n").encode("ascii", "replace"))
        sock.settimeout(wait)
        while size < 200000:
            data = sock.recv(8192)
            if not data:
                break
            chunks.append(data)
            size += len(data)
    except OSError as exc:
        raise OsintError(
            "WHOIS reply nahi aaya: {0}".format(exc),
            fix="Thodi der baad try karo.")
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return b"".join(chunks).decode("utf-8", "replace")


def whois(domain, timeout=None, query=None):
    """Public WHOIS summary. Returns {domain, server, fields, link}."""
    domain = normalise_domain(domain)
    ask = query or _whois_query
    server = "whois.iana.org"
    data = ask(server, domain, timeout)
    refer = None
    for line in (data or "").splitlines():
        match = re.match(r"(?i)^\s*(refer|whois):\s*(\S+)", line)
        if match:
            refer = match.group(2).strip()
            break
    if refer and refer.lower() != server:
        try:
            second = ask(refer, domain, timeout)
        except OsintError:
            second = ""
        if second and second.strip():
            data = second
            server = refer
    fields = parse_whois(data)
    return {
        "domain": domain,
        "server": server,
        "fields": fields,
        "link": "https://lookup.icann.org/en/lookup?q=" + domain,
    }


# --------------------------------------------------------------------- DNS
def _encode_name(name):
    parts = []
    for label in str(name or "").strip(".").split("."):
        if not label:
            continue
        raw = label.encode("idna") if any(ord(ch) > 127 for ch in label) \
            else label.encode("ascii")
        parts.append(bytes([len(raw)]) + raw)
    return b"".join(parts) + b"\x00"


def build_dns_query(name, qtype, txid=0x1234):
    qtype_code = QTYPES.get(str(qtype).upper(), qtype if isinstance(qtype, int) else 1)
    header = struct.pack(">HHHHHH", txid & 0xFFFF, 0x0100, 1, 0, 0, 0)
    return header + _encode_name(name) + struct.pack(">HH", qtype_code, 1)


def _read_dns_name(data, offset):
    labels = []
    original = offset
    jumped = False
    loops = 0
    while True:
        if offset >= len(data):
            raise ValueError("DNS name out of range")
        length = data[offset]
        if length == 0:
            offset += 1
            break
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data):
                raise ValueError("DNS pointer out of range")
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            if not jumped:
                original = offset + 2
                jumped = True
            offset = pointer
            loops += 1
            if loops > 20:
                raise ValueError("DNS pointer loop")
            continue
        offset += 1
        labels.append(data[offset:offset + length].decode("ascii", "replace"))
        offset += length
    return ".".join(labels), (original if jumped else offset)


def parse_dns_response(data):
    """Parse one DNS reply into answers. Fake bytes work in tests."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        raise ValueError("DNS packet chhota hai")
    txid, flags, qdcount, ancount, nscount, arcount = struct.unpack(
        ">HHHHHH", bytes(data[:12]))
    rcode = flags & 0x000F
    offset = 12
    for _index in range(qdcount):
        _qname, offset = _read_dns_name(data, offset)
        offset += 4
    answers = []
    sections = (("answer", ancount), ("authority", nscount),
                ("additional", arcount))
    for section, count in sections:
        for _index in range(count):
            if offset >= len(data):
                break
            name, offset = _read_dns_name(data, offset)
            if offset + 10 > len(data):
                break
            rtype, _rclass, ttl, rdlen = struct.unpack(
                ">HHIH", bytes(data[offset:offset + 10]))
            offset += 10
            rdata_start = offset
            rdata = bytes(data[offset:offset + rdlen])
            offset += rdlen
            value = None
            try:
                if rtype == 1 and rdlen == 4:
                    value = socket.inet_ntoa(rdata)
                elif rtype == 28 and rdlen == 16:
                    value = socket.inet_ntop(socket.AF_INET6, rdata)
                elif rtype in (2, 5):
                    value, _end = _read_dns_name(data, rdata_start)
                elif rtype == 15 and rdlen >= 2:
                    preference = struct.unpack(">H", rdata[:2])[0]
                    exchange, _end = _read_dns_name(data, rdata_start + 2)
                    value = "{0} {1}".format(preference, exchange)
                elif rtype == 16:
                    pieces = []
                    position = 0
                    while position < len(rdata):
                        length = rdata[position]
                        position += 1
                        pice = rdata[position:position + length]
                        pieces.append(pice.decode("utf-8", "replace"))
                        position += length
                    value = "".join(pieces)
                elif rtype == 6:
                    mname, pos = _read_dns_name(data, rdata_start)
                    rname, pos2 = _read_dns_name(data, pos)
                    numbers = bytes(data[pos2:pos2 + 20])
                    if len(numbers) == 20:
                        serial, refresh, retry, expire, minimum = struct.unpack(
                            ">IIIII", numbers)
                        value = "{0} {1} {2} {3} {4} {5} {6}".format(
                            mname, rname, serial, refresh, retry, expire,
                            minimum)
            except (ValueError, OSError, UnicodeError):
                value = None
            if value is not None:
                answers.append({
                    "section": section,
                    "name": name,
                    "type": TYPE_NAMES.get(rtype, str(rtype)),
                    "ttl": ttl,
                    "value": value,
                })
    return {"id": txid, "rcode": rcode, "answers": answers}


def _dns_exchange(server, packet, timeout=None):
    wait = _timeout(timeout)
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(wait)
        sock.sendto(packet, (server, 53))
        data, _addr = sock.recvfrom(4096)
        sock.close()
        return data
    except OSError as exc:
        raise OsintError("DNS server {0} se jawab nahi aaya: {1}".format(
            server, exc))


DNS_LOOKUP_TYPES = ("A", "AAAA", "MX", "NS", "TXT", "CNAME")
RCODE_NAMES = {1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 4: "NOTIMP", 5: "REFUSED"}


def dns_lookup(domain, timeout=None, exchange=None):
    """Ask public DNS for A/AAAA/MX/NS/TXT/CNAME. Fake exchange works."""
    domain = normalise_domain(domain)
    ask = exchange or _dns_exchange
    records = {}
    errors = {}
    for qtype in DNS_LOOKUP_TYPES:
        packet = build_dns_query(domain, qtype)
        parsed = None
        last_error = ""
        for server in DNS_SERVERS:
            try:
                raw = ask(server, packet, timeout)
                parsed = parse_dns_response(raw)
                break
            except OsintError as exc:
                last_error = str(exc)
            except Exception as exc:
                last_error = str(exc)
        if parsed is None:
            errors[qtype] = last_error or "DNS fail"
            continue
        if parsed["rcode"] != 0:
            errors[qtype] = RCODE_NAMES.get(parsed["rcode"],
                                            "RCODE {0}".format(parsed["rcode"]))
            continue
        values = [item["value"] for item in parsed["answers"]
                  if item["type"] == qtype and item["section"] == "answer"]
        if qtype == "CNAME" and not values:
            values = [item["value"] for item in parsed["answers"]
                      if item["type"] == "CNAME"]
        if values:
            records[qtype] = values
    if not records and errors:
        first = next(iter(errors.values()))
        raise OsintError(
            "DNS lookup fail hua, UD sir: {0}".format(first),
            fix="Internet check karo, ya domain check karo.")
    return {
        "domain": domain,
        "records": records,
        "errors": errors,
        "link": "https://dns.google/query?name=" + domain,
    }


# ----------------------------------------------------------------- headers
def summarise_headers(pairs):
    """Pick security headers from a header pair list. Pure function."""
    lowered = {}
    clean_pairs = []
    for name, value in pairs or []:
        name = str(name)
        value = str(value)
        clean_pairs.append((name, value))
        lowered[name.lower()] = value
    security = {key: lowered[key] for key in SECURITY_HEADERS if key in lowered}
    missing = [key for key in SECURITY_HEADERS if key not in lowered]
    selected = {}
    for key in ("server", "content-type", "content-length", "location",
                "strict-transport-security", "content-security-policy",
                "x-frame-options", "x-content-type-options", "referrer-policy",
                "permissions-policy"):
        if key in lowered:
            selected[key] = lowered[key]
    return {
        "count": len(clean_pairs),
        "headers": clean_pairs,
        "security": security,
        "missing_security": missing,
        "selected": selected,
    }


def http_headers(url, timeout=None):
    """Read HTTP status and public response headers. Link = final URL."""
    target = normalise_url(url)
    request = urllib.request.Request(target, method="GET", headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    status = 0
    final_url = target
    raw_headers = None
    try:
        with urllib.request.urlopen(request, timeout=_timeout(timeout)) as reply:
            status = getattr(reply, "status", None) or reply.getcode()
            final_url = reply.geturl() or target
            raw_headers = reply.headers
    except urllib.error.HTTPError as exc:
        status = exc.code
        final_url = target
        raw_headers = exc.headers
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError,
            ValueError) as exc:
        raise OsintError(
            "Headers nahi mile, UD sir: {0}".format(exc),
            fix="Internet aur URL check karo.")
    pairs = []
    if raw_headers is not None:
        for name, value in raw_headers.items():
            if name.lower() == "set-cookie":
                continue
            pairs.append((name, value))
    summary = summarise_headers(pairs)
    summary.update({
        "url": target,
        "final_url": final_url,
        "status": status,
        "link": final_url,
    })
    return summary


# ------------------------------------------------------------- certificate
def parse_cert_info(cert):
    """Turn an ssl.getpeercert() dict into short readable fields."""
    cert = cert if isinstance(cert, dict) else {}

    def flatten(items):
        out = {}
        for rdn in items or []:
            for pair in rdn or []:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    out[str(pair[0])] = str(pair[1])
        return out

    subject = flatten(cert.get("subject"))
    issuer = flatten(cert.get("issuer"))
    sans = []
    for item in cert.get("subjectAltName") or []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            value = "{0}:{1}".format(item[0], item[1])
            if value not in sans:
                sans.append(value)
    valid_from = str(cert.get("notBefore") or "")
    valid_to = str(cert.get("notAfter") or "")
    days_left = None
    if valid_to:
        try:
            expiry = ssl.cert_time_to_seconds(valid_to)
            days_left = int((expiry - time.time()) // 86400)
        except Exception:
            days_left = None
    return {
        "subject": subject,
        "issuer": issuer,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "days_left": days_left,
        "san": sans[:40],
        "serial": str(cert.get("serialNumber") or ""),
    }


def _fetch_cert(host, port, timeout=None):
    wait = _timeout(timeout)
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=wait) as raw:
            with context.wrap_socket(raw, server_hostname=host) as secure:
                return secure.getpeercert()
    except ssl.SSLCertVerificationError as exc:
        raise OsintError(
            "SSL certificate verify nahi hua: {0}".format(exc),
            fix="Domain aur system date check karo.")
    except (ssl.SSLError, OSError) as exc:
        raise OsintError(
            "SSL certificate nahi mila {0}:{1}: {2}".format(host, port, exc),
            fix="Internet check karo, ya domain check karo.")


def certificate(domain, port=443, timeout=None, fetcher=None):
    """Public SSL certificate summary for a domain."""
    host = normalise_domain(domain)
    fetch = fetcher or _fetch_cert
    cert = fetch(host, int(port), timeout)
    info = parse_cert_info(cert)
    info.update({
        "domain": host,
        "port": int(port),
        "link": "https://{0}/".format(host),
    })
    return info


# --------------------------------------------------------- robots / sitemap
def _fetch_text(url, timeout=None):
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/plain,application/xml,text/html,*/*;q=0.8",
    })
    try:
        with urllib.request.urlopen(request, timeout=_timeout(timeout)) as reply:
            raw = reply.read(300000)
            return {
                "status": getattr(reply, "status", None) or reply.getcode(),
                "text": raw.decode("utf-8", "replace"),
                "final_url": reply.geturl() or url,
            }
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "text": "", "final_url": url}
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError,
            ValueError) as exc:
        raise OsintError(
            "Page fetch nahi hua, UD sir: {0}".format(exc),
            fix="Internet check karo.")


def parse_robots(text):
    disallow = []
    allow = []
    sitemaps = []
    crawl_delay = None
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "disallow" and value:
            disallow.append(value)
        elif key == "allow" and value:
            allow.append(value)
        elif key == "sitemap" and value:
            sitemaps.append(value)
        elif key == "crawl-delay" and value:
            try:
                crawl_delay = float(value)
            except ValueError:
                pass
    return {
        "disallow": disallow[:100],
        "allow": allow[:100],
        "sitemaps": sitemaps[:20],
        "crawl_delay": crawl_delay,
    }


def robots_allowed(text, url, user_agent="WAVE"):
    """True when robots.txt allows this URL for WAVE. Pure function."""
    parser = urllib.robotparser.RobotFileParser()
    parser.parse((text or "").splitlines())
    try:
        return parser.can_fetch(user_agent, url) or parser.can_fetch("*", url)
    except Exception:
        return True


def robots(url, timeout=None):
    target = normalise_url(url)
    parts = urllib.parse.urlsplit(target)
    robots_url = "{0}://{1}/robots.txt".format(parts.scheme, parts.netloc)
    result = _fetch_text(robots_url, timeout)
    found = result["status"] == 200 and bool(result["text"].strip())
    parsed = parse_robots(result["text"]) if found else {
        "disallow": [], "allow": [], "sitemaps": [], "crawl_delay": None,
    }
    parsed.update({
        "url": robots_url,
        "status": result["status"],
        "found": found,
        "text": result["text"] if found else "",
        "link": robots_url,
    })
    return parsed


def allowed_by_robots(url, timeout=None):
    """Return (allowed, note). If robots.txt is absent or unreachable, allow."""
    try:
        info = robots(url, timeout)
    except OsintError as exc:
        return True, "robots.txt nahi mila ({0}); aage badh rahe hain".format(exc)
    if not info.get("found"):
        return True, "robots.txt nahi mila"
    allowed = robots_allowed(info.get("text", ""), url)
    if allowed:
        return True, "robots.txt allowed"
    return False, "robots.txt ne is page ko mana kiya"


def parse_sitemap(xml_text):
    """Return up to 100 <loc> URLs from a sitemap or sitemap index."""
    urls = []
    try:
        root = ET.fromstring((xml_text or "").strip())
    except ET.ParseError:
        return []
    for element in root.iter():
        tag = element.tag.split("}")[-1].lower()
        if tag == "loc" and element.text:
            value = element.text.strip()
            if value.startswith(("http://", "https://")) and value not in urls:
                urls.append(value)
                if len(urls) >= 100:
                    break
    return urls


def sitemap(url, timeout=None):
    target = normalise_url(url)
    parts = urllib.parse.urlsplit(target)
    sitemap_url = "{0}://{1}/sitemap.xml".format(parts.scheme, parts.netloc)
    result = _fetch_text(sitemap_url, timeout)
    found = result["status"] == 200 and bool(result["text"].strip())
    urls = parse_sitemap(result["text"]) if found else []
    return {
        "url": sitemap_url,
        "status": result["status"],
        "found": found and bool(urls),
        "urls": urls,
        "link": sitemap_url,
    }


# ------------------------------------------------------------ page title/meta
class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.title = ""
        self.meta = {}
        self.canonical = ""
        self.h1 = ""

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        data = {str(k).lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = (data.get("name") or data.get("property") or "").lower()
            content = data.get("content") or ""
            if key and content and key not in self.meta:
                self.meta[key] = content.strip()
        elif tag == "link" and "canonical" in data.get("rel", "").lower():
            self.canonical = data.get("href") or ""
        elif tag == "h1" and not self.h1:
            self.h1 = ""

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.h1 and data.strip():
            pass

    def result(self):
        meta = self.meta
        return {
            "title": " ".join(self.title.split()),
            "description": meta.get("description", ""),
            "og_title": meta.get("og:title", ""),
            "og_description": meta.get("og:description", ""),
            "og_site_name": meta.get("og:site_name", ""),
            "keywords": meta.get("keywords", ""),
            "canonical": self.canonical,
        }


def parse_meta(html_text):
    parser = _MetaParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    return parser.result()


def page_meta(url, timeout=None):
    """Title and public meta tags for a page."""
    target = normalise_url(url)
    result = _fetch_text(target, timeout)
    meta = parse_meta(result["text"])
    final_url = result["final_url"] or target
    return {
        "url": target,
        "final_url": final_url,
        "status": result["status"],
        "link": final_url,
        "title": meta.get("title", ""),
        "meta": meta,
    }


# ------------------------------------------------------------- formatting
def format_whois(data):
    fields = data.get("fields") or {}
    lines = [
        "WHOIS: {0}".format(data.get("domain")),
        "Server: {0}".format(data.get("server")),
        "Registrar: {0}".format(fields.get("registrar") or "-"),
        "Created: {0}".format(fields.get("created") or "-"),
        "Updated: {0}".format(fields.get("updated") or "-"),
        "Expires: {0}".format(fields.get("expires") or "-"),
        "Name servers: {0}".format(
            ", ".join(fields.get("name_servers") or []) or "-"),
        "Status: {0}".format(
            ", ".join(fields.get("statuses") or []) or "-"),
    ]
    if fields.get("registrant_org"):
        lines.append("Registrant org: {0}".format(fields["registrant_org"]))
    if fields.get("country"):
        lines.append("Country: {0}".format(fields["country"]))
    lines.append("Public source: {0}".format(data.get("link")))
    return "\n".join(lines)


def format_dns(data):
    records = data.get("records") or {}
    lines = ["DNS: {0}".format(data.get("domain"))]
    for qtype in DNS_LOOKUP_TYPES:
        values = records.get(qtype) or []
        if values:
            lines.append("{0}: {1}".format(qtype, ", ".join(values)))
    if not any(records.get(qtype) for qtype in DNS_LOOKUP_TYPES):
        lines.append("Koi record nahi mila.")
    for qtype, error in (data.get("errors") or {}).items():
        if qtype not in records:
            lines.append("{0}: ({1})".format(qtype, error))
    lines.append("Public source: {0}".format(data.get("link")))
    return "\n".join(lines)


def format_headers(data):
    lines = [
        "HTTP headers: {0}".format(data.get("final_url") or data.get("url")),
        "Status: {0}".format(data.get("status")),
    ]
    selected = data.get("selected") or {}
    for key in ("server", "content-type", "content-length", "location"):
        if key in selected:
            lines.append("{0}: {1}".format(key.title(), selected[key]))
    security = data.get("security") or {}
    if security:
        lines.append("Security headers:")
        for key, value in security.items():
            lines.append("  {0}: {1}".format(key, value[:160]))
    missing = data.get("missing_security") or []
    if missing:
        lines.append("Missing security headers: " + ", ".join(missing))
    lines.append("Public source: {0}".format(data.get("link")))
    return "\n".join(lines)


def format_cert(data):
    subject = data.get("subject") or {}
    issuer = data.get("issuer") or {}
    lines = [
        "SSL certificate: {0}:{1}".format(data.get("domain"), data.get("port")),
        "Subject: {0}".format(", ".join(
            "{0}={1}".format(k, v) for k, v in subject.items()) or "-"),
        "Issuer: {0}".format(", ".join(
            "{0}={1}".format(k, v) for k, v in issuer.items()) or "-"),
        "Valid from: {0}".format(data.get("valid_from") or "-"),
        "Valid to: {0}".format(data.get("valid_to") or "-"),
    ]
    if data.get("days_left") is not None:
        lines.append("Days left: {0}".format(data["days_left"]))
    if data.get("san"):
        lines.append("SAN: {0}".format(", ".join(data["san"][:12])))
    if data.get("serial"):
        lines.append("Serial: {0}".format(data["serial"]))
    lines.append("Public source: {0}".format(data.get("link")))
    return "\n".join(lines)

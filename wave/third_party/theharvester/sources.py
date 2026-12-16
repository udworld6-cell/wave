"""Free, no-API-key sources adapted from theHarvester.

Source: https://github.com/laramies/theHarvester
License: GNU GPL v2.0 (see LICENSE in this folder).
Copyright: theHarvester contributors.

Only the free sources are ported here: crt.sh, Cert Spotter, DNS records,
keyless search engines (DuckDuckGo, Mojeek), Common Crawl, HackerTarget,
Wayback CDX and Robtex. Any source that needs an API key (Shodan, Censys,
Hunter, SecurityTrails, VirusTotal, etc.) is blocked by `filter_sources` and
is never called.
"""

import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from ... import osint

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
MAX_BYTES = 2_000_000

# Source order is also the display order. Every entry is free and keyless.
SOURCE_INFO = (
    ("crtsh", "crt.sh certificate transparency"),
    ("certspotter", "SSLMate Cert Spotter public API"),
    ("dns", "Public DNS records (A, AAAA, MX, NS, TXT, CNAME)"),
    ("duckduckgo", "DuckDuckGo Instant Answer API (no key)"),
    ("mojeek", "Mojeek public search HTML (no key)"),
    ("commoncrawl", "Common Crawl public index"),
    ("hackertarget", "HackerTarget free host search"),
    ("wayback", "Internet Archive Wayback CDX"),
    ("robtex", "Robtex free passive DNS"),
)
FREE_SOURCES = tuple(item[0] for item in SOURCE_INFO)

# Kept for the filter test and the help text. These names must never run.
KEY_SOURCES = frozenset({
    "shodan", "shodan_internetdb", "shodanct", "censys", "censysearch",
    "hunter", "huntersearch", "securitytrails", "securitytrailssearch",
    "virustotal", "bevigil", "builtwith", "criminalip", "dehashed",
    "search_dehashed", "fofa", "fullhunt", "fullhuntsearch", "githubcode",
    "gitlab", "gitlabsearch", "haveibeenpwned", "hibpverified",
    "hudsonrock", "intelx", "leakix", "leaklookup", "netlas", "onyphe",
    "otx", "otxsearch", "pentesttools", "rocketreach", "securityscorecard",
    "sherlockeye", "zoomeyesearch", "bufferoverun", "dnsdumpster",
    "search_dnsdumpster", "api_endpoints", "apisguru", "darkeye",
    "dymosearch", "fullcontact", "hunterhow", "searchhunterhow",
    "subdomainapi", "subdomainfinderc99", "whoisfreaks", "whoisxml",
    "windvane", "criminalip", "scanmalware", "tombasearch", "urlscan",
})


class SourceError(Exception):
    """Clean error for a bad or key-only source."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def free_sources():
    """Return the free source names. No key-only source is ever included."""
    return list(FREE_SOURCES)


def filter_sources(sources=None):
    """Return allowed free sources, or refuse a key-only/unknown source."""
    if sources is None:
        return list(FREE_SOURCES)
    if isinstance(sources, str):
        sources = [part.strip() for part in sources.split(",") if part.strip()]
    allowed = []
    for raw in sources:
        name = str(raw or "").strip().lower()
        if name in KEY_SOURCES:
            raise SourceError(
                "Key wala source band hai: {0}. WAVE sirf free sources "
                "use karta hai.".format(name),
                fix="osint subdomains example.com")
        if name not in FREE_SOURCES:
            raise SourceError(
                "Ye free source nahi hai: {0}".format(name),
                fix="Free sources: " + ", ".join(FREE_SOURCES))
        if name not in allowed:
            allowed.append(name)
    return allowed or list(FREE_SOURCES)


def source_link(name, domain):
    domain = str(domain or "").strip().lower().rstrip(".")
    encoded = urllib.parse.quote(domain)
    if name == "crtsh":
        return "https://crt.sh/?q=%25.{0}".format(encoded)
    if name == "certspotter":
        return "https://api.certspotter.com/v1/issuances?domain={0}".format(
            encoded)
    if name == "dns":
        return "https://dns.google/query?name={0}".format(encoded)
    if name == "duckduckgo":
        return "https://duckduckgo.com/?q={0}".format(encoded)
    if name == "mojeek":
        return "https://www.mojeek.com/search?q={0}".format(encoded)
    if name == "commoncrawl":
        return "https://index.commoncrawl.org/"
    if name == "hackertarget":
        return "https://api.hackertarget.com/hostsearch/?q={0}".format(
            encoded)
    if name == "wayback":
        return "https://web.archive.org/cdx/search/cdx?url=*.{0}".format(
            encoded)
    if name == "robtex":
        return "https://freeapi.robtex.com/pdns/forward/{0}".format(encoded)
    return "https://{0}/".format(domain)


# --------------------------------------------------------------- hostnames
def normalize_hostname(value):
    """Adapted from theHarvester/lib/hostnames.py (GPL-2.0)."""
    hostname = str(value or "").strip().rstrip(".").lower()
    if not hostname:
        raise ValueError("hostname must not be empty")
    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise ValueError("hostname must be valid") from error
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise ValueError("hostname must not be an IP address")
    labels = hostname.split(".")
    if len(hostname) > 253 or any(
            not label or len(label) > 63
            or label.startswith("-") or label.endswith("-")
            or not all(ch.isalnum() or ch == "-" for ch in label)
            for label in labels):
        raise ValueError("hostname must be valid")
    return hostname


def normalize_scoped_hostname(value, target):
    """Return a hostname inside target, or None. Adapted from theHarvester."""
    if not isinstance(value, str):
        return None
    try:
        hostname = normalize_hostname(value)
        normalized_target = normalize_hostname(target)
    except ValueError:
        return None
    if hostname == normalized_target or hostname.endswith(
            "." + normalized_target):
        return hostname
    return None


def _clean_host(value, domain):
    text = str(value or "").strip().lower()
    if text.startswith("*."):
        text = text[2:]
    text = text.strip(".,;:()[]{}<>\"'")
    return normalize_scoped_hostname(text, domain)


def extract_hosts_from_text(text, domain):
    """Adapted from theHarvester parsers/myparser.py (GPL-2.0)."""
    cleaned = str(text or "")
    for tag in ("<em>", "</em>", "<b>", "</b>", "<strong>", "</strong>",
                "<wbr>", "</wbr>"):
        cleaned = cleaned.replace(tag, "")
    for char in ("<", ">", ":", "=", ";", "&", "%3a", "%3A", "%3d",
                 "%3D", "%3c", "%3C", "%2f", "%2F", "/", "\\"):
        cleaned = cleaned.replace(char, " ")
    found = set()
    for match in re.findall(r"[a-zA-Z0-9.-]+", cleaned):
        host = _clean_host(match, domain)
        if host:
            found.add(host)
    return sorted(found)


# ----------------------------------------------------------------- parsers
def parse_crtsh(payload, domain):
    """Parse crt.sh JSON (list of entries with name_value). GPL-2.0 port."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return []
    if isinstance(payload, dict):
        payload = payload.get("data") if isinstance(payload.get("data"), list) \
            else []
    if not isinstance(payload, list):
        return []
    found = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        raw = item.get("name_value") or item.get("name") or ""
        for name in str(raw).split():
            host = _clean_host(name, domain)
            if host:
                found.add(host)
    return sorted(found)


def parse_certspotter(payload, domain):
    """Parse Cert Spotter issuances (list with dns_names). GPL-2.0 port."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return []
    if isinstance(payload, dict):
        if payload.get("code"):
            return []
        payload = payload.get("data") if isinstance(payload.get("data"), list) \
            else []
    if not isinstance(payload, list):
        return []
    found = set()
    for issuance in payload:
        if not isinstance(issuance, dict):
            continue
        names = issuance.get("dns_names")
        if not isinstance(names, list):
            continue
        for raw in names:
            if isinstance(raw, str):
                host = _clean_host(raw, domain)
                if host:
                    found.add(host)
    return sorted(found)


def parse_commoncrawl(body, domain):
    """Parse Common Crawl JSON-lines URLs. GPL-2.0 port."""
    found = set()
    for line in str(body or "").splitlines():
        line = line.strip()
        if not line:
            continue
        url = line
        if line.startswith("{"):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            url = record.get("url") or record.get("original") \
                or record.get("host") or ""
        if not isinstance(url, str) or not url:
            continue
        try:
            parsed = urllib.parse.urlsplit(
                url if "://" in url else "//" + url)
            host = _clean_host(parsed.hostname or "", domain)
        except ValueError:
            host = None
        if host:
            found.add(host)
    return sorted(found)


def parse_hackertarget(body, domain):
    """Parse HackerTarget hostsearch lines `host,ip`. GPL-2.0 port."""
    text = str(body or "").strip()
    if not text or "no records found" in text.lower() \
            or "api count exceeded" in text.lower() \
            or text.lower().startswith("error"):
        return []
    found = set()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        host, _separator, _address = line.partition(",")
        if _separator:
            value = host
        else:
            parts = line.split()
            value = parts[0] if parts else ""
        cleaned = _clean_host(value, domain)
        if cleaned:
            found.add(cleaned)
    return sorted(found)


def parse_wayback(body, domain):
    """Parse Wayback CDX original URLs (one per line). GPL-2.0 port."""
    found = set()
    for line in str(body or "").splitlines():
        line = line.strip()
        if not line or line.startswith("<"):
            continue
        if line.startswith("{"):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                line = str(record.get("original") or record.get("url") or "")
        try:
            parsed = urllib.parse.urlsplit(
                line if "://" in line else "//" + line)
            host = _clean_host(parsed.hostname or "", domain)
        except ValueError:
            host = None
        if host:
            found.add(host)
    return sorted(found)


def parse_robtex(body, domain=None):
    """Parse Robtex free API JSON-lines A/AAAA records into IPs."""
    found = set()
    for line in str(body or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        rrtype = str(record.get("rrtype") or "").upper()
        rrdata = record.get("rrdata")
        if rrtype in ("A", "AAAA") and isinstance(rrdata, str):
            try:
                found.add(str(ipaddress.ip_address(rrdata)))
            except ValueError:
                continue
    return sorted(found)


def parse_duckduckgo(payload, domain):
    """Parse DuckDuckGo Instant Answer JSON text into scoped hosts."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return []
    if not isinstance(payload, dict):
        return []
    bits = []

    def walk(value):
        if isinstance(value, str):
            bits.append(value)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key in ("Image", "Icon", "Template", "Type"):
                    continue
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(payload)
    return extract_hosts_from_text(" ".join(bits), domain)


def parse_mojeek(html, domain):
    """Parse keyless Mojeek HTML search result links into scoped hosts."""
    text = str(html or "")
    found = set()
    for href in re.findall(r'href=["\']([^"\']+)', text, re.I):
        if href.startswith("//"):
            href = "https:" + href
        if not href.startswith(("http://", "https://")):
            continue
        try:
            parsed = urllib.parse.urlsplit(href)
            host = _clean_host(parsed.hostname or "", domain)
        except ValueError:
            host = None
        if host:
            found.add(host)
    for host in extract_hosts_from_text(text, domain):
        found.add(host)
    return sorted(found)


def parse_search_results(payload, domain=None):
    """Parse WAVE web.search / search-results dictionaries into pages."""
    if isinstance(payload, dict):
        results = payload.get("results") or []
    elif isinstance(payload, list):
        results = payload
    else:
        results = []
    pages = []
    seen = set()
    for item in results:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("link") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        key = url.split("#")[0].rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        pages.append({
            "title": str(item.get("title") or url)[:160],
            "url": url,
            "link": url,
            "snippet": str(item.get("snippet") or "")[:240],
            "source": "search",
        })
    return pages


# --------------------------------------------------------------- network
def fetch_url(url, timeout=8, headers=None, max_bytes=MAX_BYTES):
    """Fetch public text with stdlib only. Never raises for network errors."""
    merged = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        merged.update(headers)
    request = urllib.request.Request(url, headers=merged)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            status = getattr(reply, "status", None) or reply.getcode()
            body = reply.read(max_bytes).decode("utf-8", "replace")
            return {"status": status, "text": body,
                    "url": reply.geturl() or url, "error": ""}
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(max_bytes).decode("utf-8", "replace")
        except Exception:
            body = ""
        return {"status": exc.code, "text": body, "url": url,
                "error": "HTTP {0}".format(exc.code)}
    except Exception as exc:
        return {"status": 0, "text": "", "url": url, "error": str(exc)}


def _call_fetcher(fetcher, url, timeout):
    try:
        result = (fetcher or fetch_url)(url, timeout)
    except Exception as exc:
        return {"status": 0, "text": "", "url": url, "error": str(exc)}
    if not isinstance(result, dict):
        return {"status": 200, "text": str(result or ""), "url": url,
                "error": ""}
    text = result.get("text")
    if text is None:
        text = result.get("body", "")
    return {
        "status": result.get("status") or 0,
        "text": str(text or ""),
        "url": result.get("url") or url,
        "error": str(result.get("error") or ""),
    }


def _source_result(name, domain, hosts=None, ips=None, link=None,
                   status="ok", error="", records=None):
    data = {
        "name": name,
        "link": link or source_link(name, domain),
        "hosts": sorted(set(hosts or [])),
        "ips": sorted(set(ips or [])),
        "status": status,
        "error": error,
    }
    if records is not None:
        data["records"] = records
    return data


def _http_source(name, domain, url, parser, timeout, fetcher, limit,
                 text_parser=False, payload_parser=False):
    raw = _call_fetcher(fetcher, url, timeout)
    status = raw.get("status") or 0
    error = raw.get("error") or ""
    if status == 429:
        return _source_result(name, domain, link=url, status="rate-limited",
                              error="HTTP 429 (rate limit)")
    if status == 403:
        return _source_result(name, domain, link=url, status="blocked",
                              error="HTTP 403 (blocked)")
    if status and status >= 400:
        return _source_result(name, domain, link=url, status="error",
                              error=error or "HTTP {0}".format(status))
    if not status and error:
        return _source_result(name, domain, link=url, status="error",
                              error=error)
    text = raw.get("text") or ""
    lowered = text[:8000].lower()
    if any(marker in lowered for marker in (
            "captcha", "verify you are human", "access denied",
            "temporarily blocked")):
        return _source_result(name, domain, link=url, status="blocked",
                              error="CAPTCHA/login page; chhod diya")
    if text_parser:
        hosts = parser(text, domain)
    elif payload_parser:
        hosts = parser(text, domain)
    else:
        hosts = parser(text, domain)
    hosts = hosts[:limit]
    return _source_result(
        name, domain, hosts=hosts, link=url,
        status="ok" if hosts else "not found")


def fetch_crtsh(domain, limit=50, timeout=8, fetcher=None):
    url = ("https://crt.sh/?q=%25.{0}&exclude=expired&deduplicate=Y"
           "&output=json".format(urllib.parse.quote(domain)))
    return _http_source("crtsh", domain, url, parse_crtsh, timeout, fetcher,
                        limit)


def fetch_certspotter(domain, limit=50, timeout=8, fetcher=None):
    params = urllib.parse.urlencode({
        "domain": domain,
        "include_subdomains": "true",
        "expand": "dns_names",
    })
    url = "https://api.certspotter.com/v1/issuances?" + params
    return _http_source("certspotter", domain, url, parse_certspotter,
                        timeout, fetcher, limit)


def fetch_commoncrawl(domain, limit=50, timeout=8, fetcher=None):
    catalog_url = "https://index.commoncrawl.org/collinfo.json"
    catalog = _call_fetcher(fetcher, catalog_url, timeout)
    hosts = []
    link = source_link("commoncrawl", domain)
    if (catalog.get("status") or 0) >= 400 or catalog.get("error"):
        return _source_result("commoncrawl", domain, link=catalog_url,
                              status="error",
                              error=catalog.get("error") or "collinfo fail")
    try:
        entries = json.loads(catalog.get("text") or "[]")
    except ValueError:
        entries = []
    endpoint = ""
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            candidate = entry.get("cdx-api")
            if isinstance(candidate, str) and candidate.startswith(
                    "https://index.commoncrawl.org/"):
                endpoint = candidate
                break
    if not endpoint:
        return _source_result("commoncrawl", domain, link=catalog_url,
                              status="error", error="No Common Crawl index")
    query = urllib.parse.urlencode({
        "url": "*." + domain,
        "output": "json",
        "limit": limit,
    })
    link = endpoint + "?" + query
    raw = _call_fetcher(fetcher, link, timeout)
    if (raw.get("status") or 0) >= 400 or raw.get("error"):
        return _source_result("commoncrawl", domain, link=link,
                              status="error",
                              error=raw.get("error") or "fetch fail")
    hosts = parse_commoncrawl(raw.get("text") or "", domain)[:limit]
    return _source_result("commoncrawl", domain, hosts=hosts, link=link,
                          status="ok" if hosts else "not found")


def fetch_hackertarget(domain, limit=50, timeout=8, fetcher=None):
    url = "https://api.hackertarget.com/hostsearch/?q=" + \
        urllib.parse.quote(domain)
    return _http_source("hackertarget", domain, url, parse_hackertarget,
                        timeout, fetcher, limit)


def fetch_wayback(domain, limit=50, timeout=8, fetcher=None):
    query = urllib.parse.urlencode({
        "url": "*." + domain,
        "fl": "original",
        "collapse": "urlkey",
        "limit": limit,
    })
    url = "https://web.archive.org/cdx/search/cdx?" + query
    return _http_source("wayback", domain, url, parse_wayback, timeout,
                        fetcher, limit)


def fetch_robtex(domain, limit=50, timeout=8, fetcher=None):
    url = "https://freeapi.robtex.com/pdns/forward/" + \
        urllib.parse.quote(domain)
    raw = _call_fetcher(fetcher, url, timeout)
    status = raw.get("status") or 0
    if status == 429:
        return _source_result("robtex", domain, link=url,
                              status="rate-limited", error="HTTP 429")
    if status and status >= 400:
        return _source_result("robtex", domain, link=url, status="error",
                              error=raw.get("error") or
                              "HTTP {0}".format(status))
    if not status and raw.get("error"):
        return _source_result("robtex", domain, link=url, status="error",
                              error=raw.get("error"))
    ips = parse_robtex(raw.get("text") or "", domain)[:limit]
    return _source_result("robtex", domain, ips=ips, link=url,
                          status="ok" if ips else "not found")


def fetch_duckduckgo(domain, limit=50, timeout=8, fetcher=None):
    query = urllib.parse.urlencode({"q": domain, "format": "json",
                                    "pretty": 1})
    url = "https://api.duckduckgo.com/?" + query
    return _http_source("duckduckgo", domain, url, parse_duckduckgo, timeout,
                        fetcher, limit)


def fetch_mojeek(domain, limit=50, timeout=8, fetcher=None):
    url = "https://www.mojeek.com/search?q=" + urllib.parse.quote(domain)
    return _http_source("mojeek", domain, url, parse_mojeek, timeout,
                        fetcher, limit)


def fetch_dns(domain, limit=50, timeout=8, lookup=None):
    try:
        data = (lookup or osint.dns_lookup)(domain, timeout)
    except Exception as exc:
        return _source_result("dns", domain, link=source_link("dns", domain),
                              status="error", error=str(exc))
    records = (data or {}).get("records") or {}
    link = (data or {}).get("link") or source_link("dns", domain)
    hosts = set()
    for qtype in ("NS", "CNAME"):
        for value in records.get(qtype) or []:
            host = _clean_host(str(value).split()[-1], domain)
            if host and host != domain:
                hosts.add(host)
    for value in records.get("MX") or []:
        parts = str(value).split()
        if parts:
            host = _clean_host(parts[-1], domain)
            if host and host != domain:
                hosts.add(host)
    for value in records.get("TXT") or []:
        for match in re.findall(
                r"(?:include:|a:|mx:|ptr:|exists:)([a-z0-9.-]+)",
                str(value), re.I):
            host = _clean_host(match, domain)
            if host and host != domain:
                hosts.add(host)
    hosts = sorted(hosts)[:limit]
    status = "ok" if (hosts or records) else "not found"
    return _source_result("dns", domain, hosts=hosts, link=link,
                          status=status, records=records)


_FETCHERS = {
    "crtsh": fetch_crtsh,
    "certspotter": fetch_certspotter,
    "commoncrawl": fetch_commoncrawl,
    "hackertarget": fetch_hackertarget,
    "wayback": fetch_wayback,
    "robtex": fetch_robtex,
    "duckduckgo": fetch_duckduckgo,
    "mojeek": fetch_mojeek,
    "dns": fetch_dns,
}


def run_harvest(domain, mode="harvest", limit=50, delay=0, timeout=8,
                sources=None, fetcher=None, lookup=None, searcher=None,
                sleeper=None, stream=None):
    """Run free theHarvester sources and aggregate hosts with source links.

    `mode` is "subdomains" or "harvest". In harvest mode, if `searcher` is
    given, public search result pages are added too.
    """
    domain = osint.normalise_domain(domain)
    try:
        wanted = filter_sources(sources)
    except SourceError as exc:
        raise osint.OsintError(str(exc), fix=exc.fix)
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 50
    try:
        delay = max(0.0, float(delay))
    except (TypeError, ValueError):
        delay = 0.0
    try:
        timeout = max(1.0, float(timeout))
    except (TypeError, ValueError):
        timeout = 8.0
    sleep = sleeper or (lambda _seconds: None)
    emit = stream or (lambda _line: None)
    results = []
    host_map = {}
    ip_map = {}
    for index, name in enumerate(wanted):
        if index and delay > 0:
            sleep(delay)
        emit("Free source: {0}".format(name))
        runner = _FETCHERS[name]
        try:
            if name == "dns":
                result = runner(domain, limit, timeout, lookup=lookup)
            else:
                result = runner(domain, limit, timeout, fetcher=fetcher)
        except Exception as exc:
            result = _source_result(
                name, domain, link=source_link(name, domain),
                status="error", error=str(exc))
        results.append(result)
        emit("{0}: {1} host(s), {2} IP(s) [{3}]".format(
            name, len(result.get("hosts") or []),
            len(result.get("ips") or []), result.get("status")))
        for host in result.get("hosts") or []:
            entry = host_map.setdefault(
                host, {"host": host, "sources": [], "links": []})
            if name not in entry["sources"]:
                entry["sources"].append(name)
            if result["link"] not in entry["links"]:
                entry["links"].append(result["link"])
        for address in result.get("ips") or []:
            entry = ip_map.setdefault(
                address, {"ip": address, "sources": [], "links": []})
            if name not in entry["sources"]:
                entry["sources"].append(name)
            if result["link"] not in entry["links"]:
                entry["links"].append(result["link"])
    hosts = []
    for host in sorted(host_map):
        entry = host_map[host]
        entry["link"] = entry["links"][0] if entry["links"] else \
            source_link("dns", domain)
        hosts.append(entry)
    ips = []
    for address in sorted(ip_map):
        entry = ip_map[address]
        entry["link"] = entry["links"][0] if entry["links"] else \
            source_link("robtex", domain)
        ips.append(entry)
    hosts = hosts[:limit]
    ips = ips[:limit]
    pages = []
    notes = []
    if mode == "harvest" and searcher is not None:
        queries = ["site:" + domain, domain]
        seen = set()
        for query in queries:
            emit("Search pages: {0}".format(query))
            try:
                found = searcher(query, min(limit, 10))
            except Exception as exc:
                notes.append("Search fail: {0}".format(exc))
                continue
            for page in parse_search_results(found, domain):
                key = page["url"].split("#")[0].rstrip("/")
                if key in seen:
                    continue
                seen.add(key)
                pages.append(page)
                if len(pages) >= limit:
                    break
            if len(pages) >= limit:
                break
    return {
        "kind": "osint-harvest" if mode == "harvest" else "osint-subdomains",
        "mode": mode,
        "domain": domain,
        "options": {"limit": limit, "delay": delay, "timeout": timeout},
        "sources": results,
        "hosts": hosts,
        "ips": ips,
        "pages": pages,
        "notes": notes,
        "host_count": len(hosts),
        "ip_count": len(ips),
    }

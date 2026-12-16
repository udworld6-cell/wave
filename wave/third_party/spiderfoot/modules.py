"""Light ports of SpiderFoot free, no-key modules for WAVE.

Source: https://github.com/smicallef/spiderfoot
License: MIT (see LICENSE in this folder).
Copyright: Steve Micallef and SpiderFoot contributors.

Only the light work of free modules is here. DNS, WHOIS, SSL, headers,
robots, sitemap and title/meta reuse the Phase 14 helpers in wave.osint.
No SpiderFoot framework, no API-key module and no paid source is included.
"""

import json
import re
import socket
import urllib.parse

from ... import osint, web

# Copied from SpiderFoot modules/sfp_pageinfo.py (MIT).
PAGE_REGEXPS = {
    "URL_JAVASCRIPT": ["text/javascript", "<script "],
    "URL_FORM": ["<form ", "method=[PG]", "<input "],
    "URL_PASSWORD": ["<input.*type=[\"']*password"],
    "URL_UPLOAD": ["type=[\"']*file"],
    "URL_JAVA_APPLET": ["<applet "],
    "URL_FLASH": [r"\.swf[ '\"]"],
}

# Copied from SpiderFoot modules/sfp_strangeheaders.py (MIT).
STANDARD_HEADERS = [
    "accept-patch", "accept-ranges",
    "access-control-allow-credentials", "access-control-allow-headers",
    "access-control-allow-methods", "access-control-allow-origin",
    "access-control-expose-headers", "access-control-max-age", "age",
    "allow", "alt-svc", "cache-control", "connection",
    "content-disposition", "content-encoding", "content-language",
    "content-length", "content-location", "content-md5", "content-range",
    "content-security-policy", "content-type", "date", "delta-base",
    "etag", "expires", "im", "last-modified", "link", "location", "p3p",
    "pragma", "proxy-authenticate", "public-key-pins", "refresh",
    "retry-after", "server", "set-cookie", "status",
    "strict-transport-security", "timing-allow-origin", "tk", "trailer",
    "transfer-encoding", "upgrade", "vary", "via", "warning",
    "www-authenticate", "x-content-duration", "x-content-security-policy",
    "x-content-type-options", "x-correlation-id", "x-frame-options",
    "x-powered-by", "x-request-id", "x-ua-compatible", "x-webkit-csp",
    "x-xss-protection",
]

GENERIC_USERS = frozenset({
    "info", "sales", "support", "admin", "contact", "hello", "jobs",
    "careers", "team", "hr", "billing", "press", "office", "mail",
    "webmaster", "noreply", "no-reply", "abuse", "security",
})


def page_info(html):
    """SpiderFoot sfp_pageinfo logic: page types and external JavaScript."""
    text = str(html or "")
    found = []
    for group, patterns in PAGE_REGEXPS.items():
        for pattern in patterns:
            if re.search(pattern, text, re.IGNORECASE):
                found.append(group)
                break
    if not found:
        found.append("URL_STATIC")
    external = []
    for match in re.findall(
            r"<script.*src=['\"]?([^'\">]*)", text, re.IGNORECASE):
        if "://" in match and match not in external:
            external.append(match)
    return {"types": found, "external_js": external}


def strange_headers(pairs):
    """SpiderFoot sfp_strangeheaders logic: non-standard HTTP headers."""
    data = pairs.items() if isinstance(pairs, dict) else (pairs or [])
    strange = []
    for name, value in data:
        key = str(name)
        if key.lower() not in STANDARD_HEADERS:
            strange.append({"header": key, "value": str(value)})
    return strange


def extract_robots_disallow(text):
    """Adapted from SpiderFoot helpers.extractUrlsFromRobotsTxt (MIT)."""
    found = []
    for line in str(text or "").splitlines():
        if line.lower().startswith("disallow:"):
            match = re.match(r"disallow:\s*(.[^ #]*)", line, re.IGNORECASE)
            if match:
                found.append(match.group(1))
    return found


def extract_emails(text):
    """Adapted from SpiderFoot helpers.extractEmailsFromText (MIT)."""
    found = set()
    for match in re.findall(
            r"([\%a-zA-Z\.0-9_\-\+]+@[a-zA-Z\.0-9\-]+\.[a-zA-Z\.0-9\-]+)",
            str(text or "")):
        value = match.strip(".").lower()
        if "@" in value and "." in value.split("@", 1)[1]:
            found.add(value)
    return sorted(found)


def _email_pattern(local):
    local = str(local or "").lower()
    if local in GENERIC_USERS:
        return "generic"
    if "." in local:
        return "first.last"
    if "_" in local:
        return "first_last"
    if "-" in local:
        return "first-last"
    if any(ch.isdigit() for ch in local):
        return "name+number"
    if len(local) <= 2:
        return "short"
    return "single-word"


def email_format_hints(domain, text="", fetcher=None, timeout=8):
    """Light SpiderFoot sfp_emailformat port. Returns patterns, not people."""
    domain = osint.normalise_domain(domain)
    link = "https://www.email-format.com/d/{0}/".format(
        urllib.parse.quote(domain))
    body = str(text or "")
    error = ""
    try:
        if fetcher is not None:
            raw = fetcher(link, timeout)
            if isinstance(raw, dict):
                body += "\n" + str(raw.get("text") or raw.get("body") or "")
                error = str(raw.get("error") or "")
        else:
            raw = osint._fetch_text(link, timeout)
            body += "\n" + str(raw.get("text") or "")
    except Exception as exc:
        error = str(exc)
    emails = []
    for email in extract_emails(body):
        if email.endswith("@" + domain) and email.split("@", 1)[0]:
            # Skip masked addresses like 1a2b3c4d.1234567@example.com.
            if re.match(r"^[0-9a-f]{8}\.[0-9]{7}$", email.split("@", 1)[0]):
                continue
            emails.append(email)
    patterns = sorted({_email_pattern(email.split("@", 1)[0])
                       for email in emails})
    return {
        "module": "email_format",
        "status": "found" if patterns else "not found",
        "domain": domain,
        "patterns": patterns,
        "examples_count": len(emails),
        "link": link,
        "error": error,
    }


def _pages_from_search(found, limit):
    if isinstance(found, dict):
        results = found.get("results") or []
    elif isinstance(found, list):
        results = found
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
        })
        if len(pages) >= limit:
            break
    return pages


def run_free_modules(domain, timeout=8, limit=5, dns_lookup=None,
                     whois_lookup=None, cert_lookup=None, robots_lookup=None,
                     sitemap_lookup=None, headers_lookup=None,
                     page_fetcher=None, searcher=None, email_fetcher=None,
                     resolver=None, dns_data=None, emit=None):
    """Run the free SpiderFoot-style modules. Every result has a link."""
    domain = osint.normalise_domain(domain)
    emit = emit or (lambda _line: None)
    home = "https://{0}/".format(domain)
    dns_link = "https://dns.google/query?name=" + urllib.parse.quote(domain)
    modules = {}

    def store(name, data, link, status=None, error=""):
        if status is None:
            status = "ok" if data else "not found"
        modules[name] = {
            "module": name,
            "status": status,
            "data": data,
            "link": link,
            "error": error,
        }
        emit("SpiderFoot module {0}: {1}".format(name, status))

    # DNS resolve and reverse DNS (sfp_dnsresolve).
    try:
        if dns_data is None:
            dns_data = (dns_lookup or (
                lambda d, t: osint.dns_lookup(d, t)))(domain, timeout)
        records = (dns_data or {}).get("records") or {}
        dns_link = (dns_data or {}).get("link") or dns_link
        store("dns_resolve", {"records": records}, dns_link,
              "ok" if records else "not found",
              str((dns_data or {}).get("error") or ""))
        addresses = list(records.get("A") or []) + \
            list(records.get("AAAA") or [])
        reverse = []
        lookup_reverse = resolver or (
            lambda ip: socket.gethostbyaddr(ip)[0])
        for address in addresses[:limit]:
            link = "https://dns.google/query?name=" + \
                urllib.parse.quote(str(address))
            try:
                host = lookup_reverse(str(address))
                if isinstance(host, (list, tuple)):
                    host = host[0] if host else ""
                if host:
                    reverse.append({"ip": str(address), "host": str(host),
                                    "link": link})
            except Exception as exc:
                reverse.append({"ip": str(address), "host": "",
                                "link": link, "error": str(exc)})
        store("reverse_dns", {"results": reverse}, dns_link,
              "ok" if any(item.get("host") for item in reverse)
              else "not found")
    except Exception as exc:
        store("dns_resolve", {}, dns_link, "error", str(exc))
        store("reverse_dns", {"results": []}, dns_link, "error", str(exc))

    # WHOIS (sfp_whois).
    link = "https://lookup.icann.org/en/lookup?q=" + \
        urllib.parse.quote(domain)
    try:
        data = (whois_lookup or (
            lambda d, t: osint.whois(d, t)))(domain, timeout)
        link = (data or {}).get("link") or link
        fields = (data or {}).get("fields") or {}
        store("whois", fields, link, "ok" if fields else "not found")
    except Exception as exc:
        store("whois", {}, link, "error", str(exc))

    # SSL certificate (sfp_sslcert).
    try:
        data = (cert_lookup or (
            lambda d, t: osint.certificate(d, timeout=t)))(domain, timeout)
        link = (data or {}).get("link") or home
        store("ssl_cert", data or {}, link, "ok" if data else "not found")
    except Exception as exc:
        store("ssl_cert", {}, home, "error", str(exc))

    # Page title and meta, and page info (sfp_pageinfo).
    html_text = ""
    try:
        if page_fetcher is not None:
            raw = page_fetcher(home, timeout)
        else:
            raw = osint._fetch_text(home, timeout)
        html_text = str((raw or {}).get("text") or "")
        meta = osint.parse_meta(html_text)
        info = page_info(html_text)
        link = str((raw or {}).get("final_url") or home)
        store("page_title_meta", {"title": meta.get("title", ""),
                                  "meta": meta}, link,
              "ok" if (meta.get("title") or meta.get("description")) else
              "not found")
        store("page_info", info, link,
              "ok" if html_text else "not found")
    except Exception as exc:
        store("page_title_meta", {}, home, "error", str(exc))
        store("page_info", {}, home, "error", str(exc))

    # robots.txt (sfp_spider / helpers).
    try:
        data = (robots_lookup or (
            lambda u, t: osint.robots(u, t)))(home, timeout) or {}
        link = data.get("link") or (home + "robots.txt")
        disallow = extract_robots_disallow(data.get("text") or "")
        payload = {
            "found": bool(data.get("found")),
            "disallow": data.get("disallow") or disallow,
            "allow": data.get("allow") or [],
            "sitemaps": data.get("sitemaps") or [],
            "crawl_delay": data.get("crawl_delay"),
        }
        store("robots", payload, link,
              "ok" if payload["found"] else "not found")
    except Exception as exc:
        store("robots", {}, home + "robots.txt", "error", str(exc))

    # sitemap.xml (reuse Phase 14 parser).
    try:
        data = (sitemap_lookup or (
            lambda u, t: osint.sitemap(u, t)))(home, timeout) or {}
        link = data.get("link") or (home + "sitemap.xml")
        payload = {"found": bool(data.get("found")),
                   "urls": (data.get("urls") or [])[:100]}
        store("sitemap", payload, link,
              "ok" if payload["found"] else "not found")
    except Exception as exc:
        store("sitemap", {}, home + "sitemap.xml", "error", str(exc))

    # HTTP headers and strange headers (sfp_strangeheaders).
    try:
        data = (headers_lookup or (
            lambda u, t: osint.http_headers(u, t)))(home, timeout) or {}
        link = data.get("link") or home
        payload = {
            "status": data.get("status"),
            "security": data.get("security") or {},
            "selected": data.get("selected") or {},
            "strange": strange_headers(data.get("headers") or []),
        }
        store("http_headers", payload, link,
              "ok" if data.get("status") else "not found")
    except Exception as exc:
        store("http_headers", {}, home, "error", str(exc))

    # Email format hints (sfp_emailformat): patterns only, not addresses.
    try:
        hints = email_format_hints(domain, text=html_text,
                                   fetcher=email_fetcher, timeout=timeout)
        store("email_format", hints, hints.get("link") or
              "https://www.email-format.com/d/{0}/".format(domain),
              hints.get("status") or "not found", hints.get("error") or "")
    except Exception as exc:
        link = "https://www.email-format.com/d/{0}/".format(domain)
        store("email_format", {}, link, "error", str(exc))

    # Domain public search results (sfp_duckduckgo-like public search).
    try:
        query = "site:" + domain
        found = (searcher or (
            lambda q, c: web.search(q, count=c)))(query, limit)
        pages = _pages_from_search(found, limit)
        link = "https://duckduckgo.com/?q=" + urllib.parse.quote(query)
        store("search_results", {"results": pages}, link,
              "ok" if pages else "not found")
    except Exception as exc:
        link = "https://duckduckgo.com/?q=" + \
            urllib.parse.quote("site:" + domain)
        store("search_results", {"results": []}, link, "error", str(exc))

    return {"domain": domain, "modules": modules}

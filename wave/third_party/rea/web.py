"""Website static/runtime-page evidence helpers, adapted from REA (MIT).

REA sources adapted:
- src/application/BrowserEvidence.ts and WebNetworkCapturePort.ts (browser
  requests, headers, cookies and third-party destination evidence)
- src/application/WebSourceLocationService.ts and
  src/javascript/sourceMaps/SourceMapDecoder.ts (source map discovery)
- src/application/SourceLimitations.ts (separate limitation records)
"""

import html.parser
import re
import urllib.parse

from .evidence import add_finding, add_limitation, make_evidence

RESOURCE_ATTRS = {
    "script": "src", "link": "href", "img": "src", "iframe": "src",
    "audio": "src", "video": "src", "source": "src", "form": "action",
}


class _DeepParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.inline_scripts = []
        self.forms = []
        self.resources = []
        self._form = None
        self._in_script = False
        self._script_text = []

    def handle_starttag(self, tag, attrs):
        attrs = {key.lower(): (value or "") for key, value in attrs}
        if tag == "script":
            if attrs.get("src"):
                self.scripts.append(attrs["src"])
            else:
                self._in_script = True
                self._script_text = []
        if tag in RESOURCE_ATTRS and attrs.get(RESOURCE_ATTRS[tag]):
            self.resources.append({
                "tag": tag, "attr": RESOURCE_ATTRS[tag],
                "url": attrs[RESOURCE_ATTRS[tag]],
            })
        if tag == "form":
            self._form = {
                "action": attrs.get("action", ""),
                "method": attrs.get("method", "get").lower(),
                "enctype": attrs.get("enctype", ""),
                "inputs": [],
                "offset": self.getpos(),
            }
            self.forms.append(self._form)
        if self._form is not None and tag in ("input", "select", "textarea",
                                              "button"):
            self._form["inputs"].append({
                "tag": tag, "name": attrs.get("name", ""),
                "type": attrs.get("type", ""),
            })

    def handle_endtag(self, tag):
        if tag == "script" and self._in_script:
            self._in_script = False
            text = "".join(self._script_text).strip()
            if text:
                self.inline_scripts.append(text[:20000])
        if tag == "form":
            self._form = None

    def handle_data(self, data):
        if self._in_script:
            self._script_text.append(data)


def deep_parse(html_text):
    parser = _DeepParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    return {
        "scripts": parser.scripts[:80],
        "inline_scripts": parser.inline_scripts[:30],
        "forms": parser.forms[:30],
        "resources": parser.resources[:120],
    }


def domain_of(url):
    try:
        parts = urllib.parse.urlsplit(url)
        return (parts.hostname or "").lower()
    except ValueError:
        return ""


def _is_third_party(url, base_url):
    base = domain_of(base_url)
    host = domain_of(url)
    if not base or not host:
        return False
    return not (host == base or host.endswith("." + base)
                or base.endswith("." + host))


def enrich_website(report, url, final_url, html_text, parsed, data):
    """Add scripts/forms/network/header/cookie/third-party/source-map facts."""
    details = report.setdefault("details", {})
    deep = deep_parse(html_text)
    details["forms_detail"] = deep["forms"]
    details["inline_scripts"] = len(deep["inline_scripts"])
    details["resource_urls"] = [item["url"] for item in deep["resources"]][:80]

    # Network requests: Chromium performance entries, probe data, then HTML.
    requests = []
    for item in data.get("requests") or []:
        if isinstance(item, str):
            requests.append({"url": item, "source": "browser request"})
        elif isinstance(item, dict) and item.get("url"):
            requests.append(dict(item))
    for item in parsed.get("scripts") or []:
        if not any(existing.get("url") == item for existing in requests):
            requests.append({"url": item, "source": "script[src]",
                             "type": "script"})
    for item in deep["resources"]:
        absolute = urllib.parse.urljoin(final_url, item["url"])
        if not any(existing.get("url") == absolute for existing in requests):
            requests.append({"url": absolute, "source": "<{0} {1}>".format(
                item["tag"], item["attr"]), "type": item["tag"]})
    details["network_requests"] = requests[:120]
    details["third_party_domains"] = sorted({
        domain_of(item["url"]) for item in requests
        if _is_third_party(item["url"], final_url) and domain_of(item["url"])
    })[:60]
    details["headers"] = data.get("headers") or {}
    details["cookies"] = data.get("cookies") or []

    source_maps = []
    texts = data.get("source_map_texts") or {}
    for script in details.get("scripts") or []:
        if isinstance(script, str):
            source = script
        else:
            continue
        if source.endswith(".map") or ".js.map" in source:
            source_maps.append({"url": source, "found": True})
    for text in deep["inline_scripts"] + [
            item for item in data.get("inline_scripts") or []
            if isinstance(item, str)]:
        for match in re.finditer(r"sourceMappingURL\s*=\s*([^\s'\"*]+)",
                                 text):
            source_maps.append({"url": match.group(1), "found": True,
                                 "inline": True})
    for item in data.get("source_maps") or []:
        if isinstance(item, str):
            source_maps.append({"url": item, "found": True})
        elif isinstance(item, dict):
            source_maps.append(dict(item))
    for item in source_maps:
        item["contents_available"] = bool(
            texts.get(item.get("url")) or texts.get(item.get("url", "").rsplit(
                "/", 1)[-1]))
        if item["contents_available"]:
            raw = texts.get(item.get("url")) or texts.get(
                item.get("url", "").rsplit("/", 1)[-1])
            try:
                import json
                parsed_map = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(parsed_map, dict):
                    item["sources"] = list(parsed_map.get("sources") or [])[:40]
                    item["sources_content"] = len(
                        parsed_map.get("sourcesContent") or [])
            except Exception:
                pass
    details["source_maps"] = source_maps[:30]

    # Findings, every one with source evidence.
    if requests:
        sample = [item["url"] for item in requests[:8]]
        add_finding(
            report, "web-network", "Network requests made by page", "info",
            "{0} request(s); third-party domains: {1}.".format(
                len(requests),
                ", ".join(details["third_party_domains"][:10]) or "none"),
            [make_evidence(
                final_url, "{0} ({1})".format(item.get("type") or "request",
                                              item.get("source") or "page"),
                snippet=item["url"]) for item in requests[:6]],
            category="website")
    if details["third_party_domains"]:
        add_finding(
            report, "web-third-party", "Third-party domains", "low",
            "Page {0} third-party domain(s) se resource/request karta hai: {1}"
            .format(len(details["third_party_domains"]),
                    ", ".join(details["third_party_domains"][:20])),
            [make_evidence(
                final_url, "third-party request origin",
                snippet=domain) for domain in details["third_party_domains"][:6]],
            category="website")
    if details["headers"]:
        header_items = list(details["headers"].items())[:20]
        add_finding(
            report, "web-headers", "HTTP response headers", "info",
            "; ".join("{0}: {1}".format(k, str(v)[:80])
                      for k, v in header_items[:8]),
            [make_evidence(final_url, "response header {0}".format(key),
                           snippet=str(value)[:160])
             for key, value in header_items[:6]],
            category="website")
    if details["cookies"]:
        cookies = details["cookies"]
        names = []
        insecure = []
        for cookie in cookies:
            if isinstance(cookie, str):
                names.append(cookie.split("=", 1)[0])
                continue
            names.append(cookie.get("name") or "?")
            if not cookie.get("secure") and not cookie.get("httpOnly"):
                insecure.append(cookie.get("name") or "?")
        add_finding(
            report, "web-cookies", "Cookies set by page", "medium" if insecure
            else "info",
            "{0} cookie(s): {1}{2}".format(
                len(cookies), ", ".join(names[:12]),
                "; without Secure/HttpOnly: " + ", ".join(insecure[:8])
                if insecure else ""),
            [make_evidence(
                final_url, "Set-Cookie / document.cookie",
                snippet=name) for name in names[:8]],
            category="website")
    if deep["forms"]:
        form_text = ", ".join(
            "{0} {1}".format((form.get("method") or "get").upper(),
                             form.get("action") or "(same page)")
            for form in deep["forms"][:8])
        ev = [make_evidence(
            final_url, "HTML <form> (line {0}, col {1})".format(
                form["offset"][0], form["offset"][1]),
            snippet="{0} {1} inputs={2}".format(
                form.get("method"), form.get("action") or "(same)",
                len(form.get("inputs") or [])))
            for form in deep["forms"][:6]]
        add_finding(
            report, "web-forms", "Forms on page", "info",
            "{0} form(s): {1}".format(len(deep["forms"]), form_text),
            ev, category="website")
    if deep["inline_scripts"]:
        first = deep["inline_scripts"][0]
        add_finding(
            report, "web-inline-scripts", "Inline scripts", "info",
            "{0} inline script block(s) found.".format(
                len(deep["inline_scripts"])),
            [make_evidence(final_url, "inline <script> block",
                           snippet=" ".join(first.split())[:160])],
            category="website")
    if details["source_maps"]:
        maps = details["source_maps"]
        add_finding(
            report, "web-source-maps", "Source maps found", "info",
            "{0} source map reference(s){1}.".format(
                len(maps), "; decoded sources: " + ", ".join(
                    str(item.get("sources")) for item in maps
                    if item.get("sources")) if any(
                        item.get("sources") for item in maps) else ""),
            [make_evidence(
                final_url, "source map reference",
                snippet=str(item.get("url") or "")[:160])
             for item in maps[:5]],
            category="website")
    limitations = []
    if not data.get("headers"):
        limitations.append(
            "Response headers probe se nahi mile (fake probe ya HTTP fallback); "
            "headers claim nahi kiye.")
    if data.get("source") != "chromium":
        limitations.append(
            "Page Chromium me render nahi hua; JS-driven network requests aur "
            "cookies adhoore ho sakte hain.")
    if data.get("browser_note"):
        limitations.append(
            "Chromium fallback: {0}".format(str(data["browser_note"])[:160]))
    if not details["network_requests"]:
        limitations.append(
            "Koi network request observe nahi hua; page ka dynamic traffic "
            "establish nahi hua.")
    limitations.append(
        "Website inspection public page par hi chalti hai; authenticated/"
        "private pages aur runtime JS behaviour verify nahi hota.")
    for item in limitations:
        add_limitation(report, item)
    return report

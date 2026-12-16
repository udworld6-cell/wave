"""Deep Research for WAVE (Phase 14).

`research <topic>` makes its own plan (questions + sources), uses the existing
WAVE web search and Chromium/web page reader, checks public records for a
domain, reads pages, notes facts with their source links, compares sources
(match/mismatch), and writes:

    reports/research-<slug>-<date>.md

All local. Only public sources. Safety is enforced in code:
- leaked/breached data, pastebin dumps, private profiles, login-only data and
  personal contact details (phone, address, email, doxxing) are refused with
  a clear "public sources only" line.
- robots.txt is respected, CAPTCHA stops that site (never solved), and each
  site gets a small delay and a page cap.
"""

import json
import re
import time
import urllib.parse
from pathlib import Path

from . import config, console, memory, osint

MAX_TOPIC = 240
CAPTCHA_WORDS = (
    "captcha", "recaptcha", "hcaptcha", "verify you are human",
    "are you a robot", "i'm not a robot", "cf-challenge",
    "checking your browser", "attention required! | cloudflare",
    "challenge-platform", "ddos-guard",
)
LOGIN_WORDS = (
    "sign in to continue", "log in to continue", "sign in to view",
    "log in to view", "login required", "please sign in",
    "create an account to continue", "members only",
)
STOPWORDS = {
    "this", "that", "with", "from", "have", "has", "been", "were", "will",
    "would", "could", "should", "about", "there", "their", "which", "what",
    "where", "when", "they", "them", "then", "than", "also", "into", "over",
    "under", "more", "most", "some", "such", "only", "very", "your", "you",
    "our", "ours", "and", "the", "for", "are", "was", "not", "but", "can",
    "its", "it's", "is", "of", "to", "in", "on", "at", "by", "or", "as",
    "be", "an", "a", "does", "do", "did", "how", "who", "why", "all",
}
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_CANDIDATE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_STREAM = {"callback": None}


class ResearchError(Exception):
    """Clean research problem with one fix line."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def set_stream(func):
    """GUI hook: one line at a time while research runs."""
    _STREAM["callback"] = func


def _emit(line, stream=None):
    callback = stream if stream is not None else _STREAM.get("callback")
    if callback is not None:
        try:
            callback(str(line))
            return
        except Exception:
            pass
    console.say(str(line))


def default_sources(deep=False):
    return int(getattr(config, "RESEARCH_DEEP_SOURCES", 8) if deep
               else getattr(config, "RESEARCH_DEFAULT_SOURCES", 5))


def clamp_sources(sources, deep=False):
    if sources is None:
        return default_sources(deep)
    try:
        value = int(sources)
    except (TypeError, ValueError):
        raise ResearchError(
            "--sources ke baad number do, UD sir.",
            fix="research <topic> --sources 5")
    maximum = int(getattr(config, "RESEARCH_MAX_SOURCES", 15))
    if value < 1:
        raise ResearchError(
            "Sources kam se kam 1 chahiye, UD sir.",
            fix="research <topic> --sources 5")
    return max(1, min(value, maximum))


def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return slug[:48] or "topic"


def check_topic(topic):
    """Refuse non-public requests and personal contact / doxxing topics."""
    text = " ".join(str(topic or "").split()).strip().strip("'\"")
    if not text:
        raise ResearchError(
            "Topic do, UD sir.",
            fix='research "example.com"')
    if len(text) > MAX_TOPIC:
        raise ResearchError(
            "Topic bahut lamba hai ({0} chars max), UD sir.".format(
                MAX_TOPIC),
            fix="Chhota topic do.")
    reason = osint.refusal_reason(text)
    if reason:
        raise ResearchError(
            "Nahi, UD sir. WAVE sirf public sources use karta hai "
            "(public sources only). Mane: {0}. Leaked database, breached "
            "data, private profile, login ke peeche ka data aur personal "
            "contact details band hain.".format(reason),
            fix="Sirf public topic ya public professional info do.")
    return text


def parse_args(argument):
    """`research <topic> [--deep] [--sources N]` -> dict."""
    tokens = str(argument or "").split()
    deep = False
    sources = None
    words = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--deep":
            deep = True
        elif token == "--sources":
            index += 1
            if index >= len(tokens):
                raise ResearchError(
                    "--sources ke baad number do, UD sir.",
                    fix="research <topic> --sources 5")
            try:
                sources = int(tokens[index])
            except ValueError:
                raise ResearchError(
                    "--sources ke baad number do, UD sir.",
                    fix="research <topic> --sources 5")
        elif token.startswith("--sources="):
            try:
                sources = int(token.split("=", 1)[1])
            except ValueError:
                raise ResearchError(
                    "--sources ke baad number do, UD sir.",
                    fix="research <topic> --sources 5")
        elif token.startswith("--"):
            raise ResearchError(
                "Ye option WAVE nahi jaanta: {0}".format(token),
                fix="research <topic> [--deep] [--sources N]")
        else:
            words.append(token)
        index += 1
    topic = " ".join(words).strip()
    if not topic:
        raise ResearchError(
            "Topic do, UD sir.",
            fix='research "example.com"')
    check_topic(topic)
    clamp_sources(sources, deep)
    return {"topic": topic, "deep": deep, "sources": sources}


def extract_domain(text):
    """Return a public domain when the topic is a domain or URL."""
    raw = str(text or "").strip().strip("'\"")
    if not raw:
        return ""
    candidate = raw.split()[0].strip(".,;:!?()[]{}<>\"'")
    if "://" in candidate or ("." in candidate and "/" in candidate):
        try:
            return osint.normalise_domain(candidate)
        except osint.OsintError:
            return ""
    if "." not in candidate:
        return ""
    try:
        return osint.normalise_domain(candidate)
    except osint.OsintError:
        return ""


def make_plan(topic, deep=False, sources=None):
    """Build the research plan: questions, queries and source plan."""
    target = check_topic(topic)
    wanted = clamp_sources(sources, deep)
    subject = target.strip().strip('"')
    domain = extract_domain(target)
    questions = [
        "What is {0} and what does it do publicly?".format(subject),
        "Who runs, owns or publishes {0} publicly?".format(subject),
        "What are the latest public updates about {0}?".format(subject),
    ]
    if domain:
        questions.append(
            "What do public records say about {0} (WHOIS, DNS, HTTP "
            "headers, SSL)?".format(domain))
    else:
        questions.append(
            "Which official pages, docs or public records cover {0}?".format(
                subject))
    if deep:
        questions.extend([
            "What technical or security facts are public about {0}?".format(
                subject),
            "What do independent sources, reviews or comparisons say about "
            "{0}?".format(subject),
            "Are there public risks, disputes or official statements about "
            "{0}?".format(subject),
        ])
    queries = [subject]
    if deep:
        queries.extend([subject + " official", subject + " news",
                        subject + " review"])
    else:
        queries.append(subject + " official")
    if domain:
        queries.append(domain)
    deduped = []
    for item in queries:
        item = " ".join(item.split())
        if item and item not in deduped:
            deduped.append(item)
    source_plan = [
        "Web search with existing WAVE web tools (DuckDuckGo/Bing, no key)",
        "Open pages with existing Chromium reader (fallback: WAVE web fetch)",
        "Check robots.txt, stop on CAPTCHA, keep a small delay per site",
        "Take page title, meta and readable text as notes with links",
    ]
    if domain:
        source_plan.append(
            "Public records for {0}: WHOIS, DNS, HTTP headers, SSL "
            "certificate, robots.txt, sitemap".format(domain))
    return {
        "topic": target,
        "subject": subject,
        "slug": slugify(subject),
        "deep": bool(deep),
        "sources": wanted,
        "questions": questions,
        "search_queries": deduped,
        "source_plan": source_plan,
        "domain": domain,
    }


# --------------------------------------------------------------- detection
def detect_captcha(text):
    lowered = (text or "").lower()[:8000]
    return [word for word in CAPTCHA_WORDS if word in lowered]


def detect_login_wall(text):
    lowered = (text or "").lower()
    if len(lowered) < 5000 and any(word in lowered for word in LOGIN_WORDS):
        return True
    return False


def redact_personal(text):
    """Remove e-mail and phone-like personal details from report text."""
    out = EMAIL_RE.sub("[redacted]", str(text or ""))

    def replace(match):
        digits = re.sub(r"\D", "", match.group(0))
        if 10 <= len(digits) <= 15:
            return "[redacted]"
        return match.group(0)

    return PHONE_CANDIDATE_RE.sub(replace, out)


# ------------------------------------------------------------ default tools
def default_search(query, count):
    from . import web
    return web.search(query, count=count)


def default_reader(url):
    """Open with existing WAVE Chromium helper first, then web.fetch."""
    from . import web
    try:
        fallback = web._browser_read(url)
        if fallback:
            title, text, final_url = fallback
            text = str(text or "")
            if len(text.strip()) >= 80:
                return {
                    "title": str(title or ""),
                    "url": url,
                    "final_url": final_url or url,
                    "text": text,
                    "via": "chromium",
                }
    except Exception:
        pass
    page = web.fetch(url)
    page = dict(page or {})
    page["via"] = "web.fetch"
    return page


def default_osint(domain):
    jobs = (
        ("whois", lambda: osint.whois(domain)),
        ("dns", lambda: osint.dns_lookup(domain)),
        ("headers", lambda: osint.http_headers("https://{0}/".format(domain))),
        ("cert", lambda: osint.certificate(domain)),
        ("robots", lambda: osint.robots("https://{0}/".format(domain))),
        ("sitemap", lambda: osint.sitemap("https://{0}/".format(domain))),
    )
    results = {}
    for key, job in jobs:
        try:
            results[key] = job()
        except Exception as exc:
            results[key] = {"error": str(exc)}
    return results


# ---------------------------------------------------------------- analysis
def _key_terms(text):
    tokens = re.findall(r"[a-z0-9][a-z0-9._-]*", str(text or "").lower())
    terms = set()
    for token in tokens:
        if token in STOPWORDS:
            continue
        if len(token) >= 4 or (len(token) >= 2 and any(ch.isdigit() for ch in token)):
            terms.add(token)
    return terms


def _numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?", str(text or "")))


def extract_claim_texts(text, topic, limit=2):
    """Pick up to `limit` useful sentences mentioning the topic."""
    clean = " ".join(str(text or "").split())
    sentences = [item.strip() for item in
                 re.split(r"(?<=[.!?])\s+|\n+", str(text or ""))
                 if len(item.strip()) >= 35]
    if not sentences and clean:
        sentences = [clean[:220]]
    topic_terms = _key_terms(topic)
    scored = []
    for index, sentence in enumerate(sentences):
        overlap = len(_key_terms(sentence) & topic_terms)
        score = overlap * 2 + min(len(sentence), 240) / 1000.0
        scored.append((score, index, sentence))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen = sorted(scored[:limit], key=lambda item: item[1])
    out = []
    for _score, _index, sentence in chosen:
        sentence = redact_personal(" ".join(sentence.split()))
        if len(sentence) > 240:
            sentence = sentence[:237].rstrip() + "..."
        if sentence:
            out.append(sentence)
    return out


def compare_claims(claims):
    """Compare claims from different sources: match or number mismatch."""
    matches = []
    mismatches = []
    seen = set()
    for i in range(len(claims)):
        for j in range(i + 1, len(claims)):
            first = claims[i]
            second = claims[j]
            if first.get("source_id") == second.get("source_id"):
                continue
            if first.get("question") != second.get("question"):
                continue
            terms_a = _key_terms(first.get("text", ""))
            terms_b = _key_terms(second.get("text", ""))
            shared = terms_a & terms_b
            if len(shared) < 2:
                continue
            numbers_a = _numbers(first.get("text", ""))
            numbers_b = _numbers(second.get("text", ""))
            pair = tuple(sorted((first.get("source_id"),
                                 second.get("source_id"))))
            if numbers_a and numbers_b and not (numbers_a & numbers_b):
                key = ("mismatch", pair, tuple(sorted(shared))[:4],
                       tuple(sorted(numbers_a)), tuple(sorted(numbers_b)))
                if key not in seen:
                    seen.add(key)
                    mismatches.append({
                        "claim_a": first, "claim_b": second,
                        "shared": sorted(shared)[:5],
                        "numbers_a": sorted(numbers_a),
                        "numbers_b": sorted(numbers_b),
                    })
            else:
                key = ("match", pair, tuple(sorted(shared))[:4])
                if key not in seen:
                    seen.add(key)
                    matches.append({
                        "claim_a": first, "claim_b": second,
                        "shared": sorted(shared)[:5],
                    })
    return {"matches": matches[:15], "mismatches": mismatches[:15]}


def build_conclusion(report):
    sources = report.get("sources") or []
    claims = report.get("claims") or []
    pages = [item for item in sources if item.get("kind") == "page"]
    records = len(sources) - len(pages)
    lines = [
        "{0} public source(s) padhe gaye ({1} web page, {2} public record) "
        "aur {3} note nikale gaye.".format(
            len(sources), len(pages), records, len(claims)),
    ]
    if claims:
        first = claims[0]
        lines.append(
            "Main point: {0} (Source: [{1}]({2}))".format(
                first["text"], first["source_id"], first["link"]))
    matches = report.get("matches") or []
    if matches:
        match = matches[0]
        lines.append(
            "Match: {0} jagah doosre sources ne same baat kahi, jaise "
            "\"{1}\" (Sources: [{2}]({3}), [{4}]({5})).".format(
                len(matches), ", ".join(match.get("shared") or []),
                match["claim_a"]["source_id"], match["claim_a"]["link"],
                match["claim_b"]["source_id"], match["claim_b"]["link"]))
    else:
        lines.append("Match: do sources ke beech clear match nahi mila.")
    mismatches = report.get("mismatches") or []
    if mismatches:
        mismatch = mismatches[0]
        lines.append(
            "Mismatch: {0} jagah sources ki baat alag thi; numbers {1} vs "
            "{2} (Sources: [{3}]({4}), [{5}]({6})).".format(
                len(mismatches),
                ", ".join(mismatch.get("numbers_a") or []),
                ", ".join(mismatch.get("numbers_b") or []),
                mismatch["claim_a"]["source_id"], mismatch["claim_a"]["link"],
                mismatch["claim_b"]["source_id"], mismatch["claim_b"]["link"]))
    else:
        lines.append("Mismatch: koi clear mismatch nahi mila.")
    used = {claim.get("source_id") for claim in claims}
    lonely = [item["id"] for item in sources if item.get("id") not in used]
    if lonely:
        lines.append(
            "Kuch sources ({0}) se koi claim nahi nikla; unhe context ke "
            "liye rakha gaya hai.".format(", ".join(lonely)))
    lines.append(
        "Ye report sirf public sources par hai. Bade faisle se pehle links "
        "khud kholo.")
    return lines


def render_report(report):
    lines = [
        "# Research report: {0}".format(report.get("topic")),
        "",
        "- Date: {0}".format(report.get("date")),
        "- Mode: {0}".format("deep" if report.get("deep") else "standard"),
        "- Sources wanted: {0}".format(report.get("sources_wanted")),
        "- Sources found: {0}".format(len(report.get("sources") or [])),
        "- Safety: public sources only. No leaked data, no private profiles, "
        "no personal contact details.",
        "",
        "## Plan",
        "",
        "### Questions",
    ]
    for index, question in enumerate(report.get("questions") or [], 1):
        lines.append("{0}. {1}".format(index, question))
    lines.extend(["", "### Source plan"])
    for item in report.get("source_plan") or []:
        lines.append("- " + str(item))
    lines.extend(["", "### Search queries"])
    for item in report.get("search_queries") or []:
        lines.append("- " + str(item))
    lines.extend(["", "## Sources"])
    if not report.get("sources"):
        lines.append("- Koi source nahi mila.")
    for source in report.get("sources") or []:
        kind = source.get("kind") or "source"
        via = " ({0})".format(source["via"]) if source.get("via") else ""
        lines.extend([
            "",
            "### {0}. {1}".format(source.get("id"), source.get("title")),
            "- Link: {0}".format(source.get("link")),
            "- Type: {0}{1}".format(kind, via),
            "- Found: {0}".format(source.get("found") or "-"),
        ])
        meta = source.get("meta") or {}
        bits = []
        if meta.get("title"):
            bits.append("title: " + str(meta["title"])[:120])
        if meta.get("description"):
            bits.append("description: " + str(meta["description"])[:160])
        if meta.get("og_title"):
            bits.append("og:title: " + str(meta["og_title"])[:120])
        if meta.get("og_site_name"):
            bits.append("site: " + str(meta["og_site_name"])[:80])
        if meta.get("canonical"):
            bits.append("canonical: " + str(meta["canonical"])[:160])
        if bits:
            lines.append("- Meta: " + "; ".join(bits))
    lines.extend(["", "## Findings"])
    questions = report.get("questions") or ["Findings"]
    claims = report.get("claims") or []
    for qindex, question in enumerate(questions):
        lines.extend(["", "### Q{0}. {1}".format(qindex + 1, question)])
        qclaims = [claim for claim in claims
                   if claim.get("question") == qindex]
        if not qclaims:
            lines.append("(Is sawal par koi seedha source claim nahi mila.)")
        for claim in qclaims:
            lines.append("- {0} — Source: [{1}]({2})".format(
                claim.get("text"), claim.get("source_id"),
                claim.get("link")))
    lines.extend(["", "## Match aur Mismatch", "", "### Match"])
    if report.get("matches"):
        for match in report["matches"]:
            first = match["claim_a"]
            second = match["claim_b"]
            lines.append(
                "- Sources agree on: {0} — Sources: [{1}]({2}), "
                "[{3}]({4})".format(
                    ", ".join(match.get("shared") or []),
                    first["source_id"], first["link"],
                    second["source_id"], second["link"]))
    else:
        lines.append("- Koi clear match nahi mila.")
    lines.extend(["", "### Mismatch"])
    if report.get("mismatches"):
        for mismatch in report["mismatches"]:
            first = mismatch["claim_a"]
            second = mismatch["claim_b"]
            lines.append(
                "- Sources me farak: numbers {0} vs {1} (shared: {2}) — "
                "Sources: [{3}]({4}) vs [{5}]({6})".format(
                    ", ".join(mismatch.get("numbers_a") or []),
                    ", ".join(mismatch.get("numbers_b") or []),
                    ", ".join(mismatch.get("shared") or []),
                    first["source_id"], first["link"],
                    second["source_id"], second["link"]))
    else:
        lines.append("- Koi clear mismatch nahi mila.")
    if report.get("notes"):
        lines.extend(["", "## Notes"])
        for note in report["notes"]:
            lines.append("- " + str(note))
    lines.extend(["", "## Conclusion", ""])
    for item in report.get("conclusion") or []:
        lines.append("- " + str(item))
    lines.append("")
    return "\n".join(lines)


def reports_dir():
    return Path(config.REPORTS_DIR)


def save_report(report, folder=None):
    folder = Path(folder or reports_dir())
    folder.mkdir(parents=True, exist_ok=True)
    stamp = report.get("stamp") or time.strftime("%Y%m%d")
    base = "research-{0}-{1}".format(report.get("slug") or "topic", stamp)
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
    files = sorted(folder.glob("research-*.json"),
                   key=lambda item: item.stat().st_mtime, reverse=True)
    for item in files:
        try:
            data = json.loads(item.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("kind") == "research":
            return data
    return None


# ----------------------------------------------------------------- session
class Research:
    """One research run. Everything network-related can be injected."""

    def __init__(self, topic, deep=False, sources=None, searcher=None,
                 reader=None, osint_runner=None, stream=None,
                 robots_checker=None, host_delay=None, max_per_host=None,
                 sleeper=None, save=True, report_dir=None):
        self.raw_topic = topic
        self.topic = check_topic(topic)
        self.deep = bool(deep)
        self.sources_wanted = clamp_sources(sources, self.deep)
        self.searcher = searcher or default_search
        self.reader = reader or default_reader
        self.osint_runner = osint_runner or default_osint
        self.stream = stream
        self.robots_checker = robots_checker
        self.host_delay = float(
            host_delay if host_delay is not None
            else getattr(config, "RESEARCH_HOST_DELAY", 0.8))
        self.max_per_host = int(
            max_per_host if max_per_host is not None
            else getattr(config, "RESEARCH_MAX_PER_HOST", 3))
        self.sleeper = sleeper or time.sleep
        self.save_enabled = bool(save)
        self.report_dir = report_dir
        self.plan = None
        self.sources = []
        self.claims = []
        self.matches = []
        self.mismatches = []
        self.notes = []
        self.captcha_hosts = set()
        self.host_last = {}
        self.host_counts = {}
        self.robots_cache = {}

    def emit(self, line):
        _emit(line, self.stream)

    def _next_source_id(self):
        return "S{0}".format(len(self.sources) + 1)

    def _add_source(self, kind, title, link, found="", via="", meta=None):
        source = {
            "id": self._next_source_id(),
            "kind": kind,
            "title": str(title or link)[:160],
            "link": link,
            "found": found,
            "via": via,
        }
        if meta:
            source["meta"] = meta
        self.sources.append(source)
        return source

    def _add_claim(self, source, text, question=0):
        text = redact_personal(" ".join(str(text or "").split()))
        if not text:
            return
        self.claims.append({
            "question": int(question),
            "text": text[:400],
            "source_id": source["id"],
            "link": source["link"],
            "source_title": source["title"],
        })

    def _records_question(self):
        return 3 if len((self.plan or {}).get("questions") or []) > 3 else 0

    def _collect_osint(self, domain):
        self.emit(
            "Public records: WHOIS, DNS, headers, certificate, robots.txt, "
            "sitemap ({0})".format(domain))
        try:
            records = self.osint_runner(domain)
        except Exception as exc:
            self.notes.append("Public records fail ({0}): {1}".format(
                domain, exc))
            self.emit("Public records fail: {0}".format(exc))
            return
        if not isinstance(records, dict):
            return
        qindex = self._records_question()
        for key in ("whois", "dns", "headers", "cert", "robots", "sitemap"):
            record = records.get(key)
            if not isinstance(record, dict):
                continue
            if record.get("error"):
                self.notes.append("Record {0} fail: {1}".format(
                    key, record["error"]))
                self.emit("Record {0} fail: {1}".format(
                    key, record["error"]))
                continue
            link = record.get("link") or "https://{0}/".format(domain)
            if key == "whois":
                fields = record.get("fields") or {}
                bits = []
                if fields.get("registrar"):
                    bits.append("registrar " + fields["registrar"])
                if fields.get("created"):
                    bits.append("created " + fields["created"])
                if fields.get("expires"):
                    bits.append("expires " + fields["expires"])
                if fields.get("updated"):
                    bits.append("updated " + fields["updated"])
                if fields.get("name_servers"):
                    bits.append("name servers " + ", ".join(
                        fields["name_servers"][:5]))
                if fields.get("statuses"):
                    bits.append("status " + ", ".join(fields["statuses"][:4]))
                if fields.get("registrant_org"):
                    bits.append("registrant org " + fields["registrant_org"])
                if fields.get("country"):
                    bits.append("country " + fields["country"])
                if not bits:
                    continue
                source = self._add_source(
                    "whois", "WHOIS — {0}".format(domain), link,
                    found="; ".join(bits)[:240])
                self._add_claim(source, "WHOIS: " + "; ".join(bits) + ".",
                                qindex)
                self.emit("WHOIS mila: " + (fields.get("registrar") or
                                            "record mila"))
            elif key == "dns":
                rows = record.get("records") or {}
                bits = []
                for qtype in ("A", "AAAA", "MX", "NS", "TXT", "CNAME"):
                    values = rows.get(qtype) or []
                    if values:
                        bits.append("{0} {1}".format(
                            qtype, ", ".join(str(v) for v in values[:4])))
                if not bits:
                    continue
                source = self._add_source(
                    "dns", "DNS — {0}".format(domain), link,
                    found="; ".join(bits)[:240])
                self._add_claim(source, "DNS records: " + "; ".join(bits) + ".",
                                qindex)
                self.emit("DNS mila: {0} record type".format(len(rows)))
            elif key == "headers":
                selected = record.get("selected") or {}
                security = record.get("security") or {}
                bits = ["HTTP {0}".format(record.get("status"))]
                if selected.get("server"):
                    bits.append("server " + str(selected["server"]))
                if selected.get("content-type"):
                    bits.append("content-type " + str(selected["content-type"]))
                if security:
                    bits.append("security headers: " + ", ".join(security))
                else:
                    bits.append("koi common security header nahi mila")
                source = self._add_source(
                    "headers", "HTTP headers — {0}".format(
                        record.get("final_url") or domain),
                    record.get("link") or link,
                    found="; ".join(bits)[:240])
                self._add_claim(source, "HTTP headers: " + "; ".join(bits) + ".",
                                qindex)
                self.emit("HTTP headers: status {0}".format(
                    record.get("status")))
            elif key == "cert":
                subject = record.get("subject") or {}
                issuer = record.get("issuer") or {}
                bits = []
                name = subject.get("commonName") or domain
                bits.append("subject CN " + str(name))
                if issuer.get("organizationName"):
                    bits.append("issuer " + str(issuer["organizationName"]))
                if issuer.get("commonName"):
                    bits.append("issuer CN " + str(issuer["commonName"]))
                if record.get("valid_to"):
                    bits.append("valid to " + str(record["valid_to"]))
                if record.get("days_left") is not None:
                    bits.append("days left {0}".format(record["days_left"]))
                if record.get("san"):
                    bits.append("SAN count {0}".format(len(record["san"])))
                source = self._add_source(
                    "cert", "SSL certificate — {0}".format(domain), link,
                    found="; ".join(bits)[:240])
                self._add_claim(source, "SSL certificate: " + "; ".join(bits) +
                                ".", qindex)
                self.emit("SSL certificate mila: " + str(name))
            elif key == "robots":
                if not record.get("found"):
                    self.notes.append(
                        "robots.txt nahi mila ya khali hai: {0}".format(
                            record.get("url") or link))
                    continue
                disallow = record.get("disallow") or []
                sitemaps = record.get("sitemaps") or []
                bits = ["{0} Disallow rule(s)".format(len(disallow))]
                if sitemaps:
                    bits.append("{0} sitemap link(s)".format(len(sitemaps)))
                source = self._add_source(
                    "robots", "robots.txt — {0}".format(domain), link,
                    found="; ".join(bits))
                self._add_claim(source, "robots.txt: " + "; ".join(bits) + ".",
                                qindex)
                self.emit("robots.txt: " + "; ".join(bits))
            elif key == "sitemap":
                urls = record.get("urls") or []
                if not record.get("found") or not urls:
                    self.notes.append(
                        "sitemap.xml nahi mila ya khali hai: {0}".format(
                            record.get("url") or link))
                    continue
                source = self._add_source(
                    "sitemap", "sitemap.xml — {0}".format(domain), link,
                    found="{0} URL(s), first: {1}".format(
                        len(urls), urls[0][:160]))
                self._add_claim(
                    source, "sitemap.xml me {0} public URL(s) hain; pehla: "
                    "{1}.".format(len(urls), urls[0][:160]), qindex)
                self.emit("sitemap.xml mila: {0} URL(s)".format(len(urls)))

    def _search_candidates(self):
        candidates = []
        seen = set()
        count = max(self.sources_wanted * 2, 5)
        for query in self.plan.get("search_queries") or []:
            self.emit("Search: {0}".format(query))
            try:
                found = self.searcher(query, count)
            except Exception as exc:
                self.notes.append("Search fail \"{0}\": {1}".format(
                    query, exc))
                self.emit("Search fail: {0}".format(exc))
                continue
            results = found.get("results") if isinstance(found, dict) else found
            added = 0
            for item in results or []:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or item.get("link") or "").strip()
                if not url.startswith(("http://", "https://")):
                    continue
                key = url.split("#")[0].rstrip("/")
                if key in seen:
                    continue
                seen.add(key)
                candidates.append({
                    "url": url,
                    "title": str(item.get("title") or url),
                    "snippet": str(item.get("snippet") or ""),
                    "query": query,
                })
                added += 1
            self.emit("Search results: {0} naye link".format(added))
        return candidates

    def _check_robots(self, url):
        if self.robots_checker is not None:
            allowed = bool(self.robots_checker(url))
            return allowed, ("robots.txt allowed" if allowed else
                             "robots.txt ne mana kiya")
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if host in self.robots_cache:
            return self.robots_cache[host]
        allowed, note = osint.allowed_by_robots(url)
        self.robots_cache[host] = (allowed, note)
        return allowed, note

    def _rate_wait(self, host):
        if self.host_delay <= 0:
            self.host_last[host] = time.time()
            return
        last = self.host_last.get(host)
        if last is not None:
            remain = self.host_delay - (time.time() - last)
            if remain > 0:
                self.emit("Rate limit: {0} par {1:.1f}s ruk raha hoon".format(
                    host, remain))
                self.sleeper(remain)
        self.host_last[host] = time.time()

    def _extract_page_claims(self, text, source):
        limit = 3 if self.deep else 2
        sentences = extract_claim_texts(
            text, self.topic + " " + self.plan["subject"], limit=limit)
        question_terms = [_key_terms(item)
                          for item in self.plan.get("questions") or [""]]
        for sentence in sentences:
            terms = _key_terms(sentence)
            best = 0
            best_score = -1
            for index, qterms in enumerate(question_terms):
                overlap = len(terms & qterms)
                if overlap > best_score:
                    best_score = overlap
                    best = index
            if best_score <= 0:
                best = 0
            self._add_claim(source, sentence, best)

    def _read_pages(self, candidates):
        pages_added = 0
        for candidate in candidates:
            if pages_added >= self.sources_wanted:
                break
            raw_url = candidate["url"]
            try:
                url = osint.normalise_url(raw_url)
            except osint.OsintError as exc:
                self.notes.append("Skip URL {0}: {1}".format(
                    raw_url[:160], exc))
                continue
            host = urllib.parse.urlsplit(url).hostname or ""
            if host in self.captcha_hosts:
                self.emit("CAPTCHA ke baad {0} skip".format(host))
                continue
            if self.host_counts.get(host, 0) >= self.max_per_host:
                self.emit("Rate limit: {0} par {1} page ho gaye, aage "
                          "skip".format(host, self.max_per_host))
                self.notes.append(
                    "Rate limit: {0} par {1} se zyada page nahi khole.".format(
                        host, self.max_per_host))
                continue
            allowed, note = self._check_robots(url)
            if not allowed:
                self.emit("robots.txt ne mana: {0}".format(url))
                self.notes.append(
                    "robots.txt ne mana kiya: {0} ({1})".format(url, note))
                continue
            self._rate_wait(host)
            self.host_counts[host] = self.host_counts.get(host, 0) + 1
            self.emit("Page khol raha hoon: {0}".format(url))
            try:
                page = self.reader(url)
            except Exception as exc:
                self.emit("Page fail: {0} ({1})".format(url, exc))
                self.notes.append("Page fail {0}: {1}".format(
                    url[:160], exc))
                continue
            if not isinstance(page, dict):
                page = {}
            text = str(page.get("text") or "")
            html_text = str(page.get("html") or "")
            title = str(page.get("title") or candidate.get("title") or url)
            final_url = str(page.get("final_url") or page.get("url") or url)
            captcha = detect_captcha(text + " " + html_text)
            if captcha:
                self.emit(
                    "CAPTCHA mila ({0}): {1}. Solve nahi karunga, is site par "
                    "ruk raha hoon.".format(captcha[0], host))
                self.captcha_hosts.add(host)
                self.notes.append(
                    "CAPTCHA mila {0} par; WAVE ruk gaya, solve nahi kiya. "
                    "Link: {1}".format(host, url))
                continue
            if detect_login_wall(text):
                self.emit("Login ke peeche page hai, skip: {0}".format(url))
                self.notes.append(
                    "Login ke peeche page skip kiya (public nahi): {0}".format(
                        url))
                continue
            if not text.strip():
                self.notes.append("Page par text nahi mila: {0}".format(url))
                continue
            meta = osint.parse_meta(html_text) if html_text else {}
            if meta.get("title") and not page.get("title"):
                title = meta["title"]
            snippet = meta.get("description") or candidate.get("snippet") \
                or text[:160]
            found = redact_personal(" ".join(str(snippet).split()))[:240]
            source = self._add_source(
                "page", title[:140] or url, final_url or url, found=found,
                via=str(page.get("via") or ""), meta=meta or None)
            before = len(self.claims)
            self._extract_page_claims(text, source)
            added = len(self.claims) - before
            self.emit("Mila: {0} ({1} note)".format(
                (title[:70] or url), added))
            pages_added += 1

    def execute(self):
        self.plan = make_plan(self.topic, self.deep, self.sources_wanted)
        self.sources_wanted = self.plan["sources"]
        self.emit("Research plan ready: {0} sawal, {1} sources, mode "
                  "{2}".format(len(self.plan["questions"]),
                               self.sources_wanted,
                               "deep" if self.deep else "standard"))
        domain = self.plan.get("domain") or ""
        if domain:
            self._collect_osint(domain)
        candidates = self._search_candidates()
        self._read_pages(candidates)
        if not self.sources:
            raise ResearchError(
                "Koi public source nahi mila, UD sir. Internet, topic ya "
                "--sources check karo.",
                fix='research "example.com"')
        comparison = compare_claims(self.claims)
        self.matches = comparison["matches"]
        self.mismatches = comparison["mismatches"]
        now = time.localtime()
        report = {
            "schema": 1,
            "kind": "research",
            "topic": self.topic,
            "slug": self.plan["slug"],
            "domain": domain,
            "date": time.strftime("%Y-%m-%d %H:%M:%S", now),
            "stamp": time.strftime("%Y%m%d", now),
            "deep": self.deep,
            "sources_wanted": self.sources_wanted,
            "questions": self.plan["questions"],
            "source_plan": self.plan["source_plan"],
            "search_queries": self.plan["search_queries"],
            "sources": self.sources,
            "claims": self.claims,
            "matches": self.matches,
            "mismatches": self.mismatches,
            "notes": self.notes,
        }
        report["conclusion"] = build_conclusion(report)
        if self.save_enabled:
            md_path, json_path = save_report(report, self.report_dir)
            report["report_path"] = md_path
            report["json_path"] = json_path
            try:
                Path(json_path).write_text(
                    json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
            except OSError:
                pass
            self.emit("Report saved: {0}".format(md_path))
            short = " ".join(report["conclusion"][:2])[:240]
            note_text = (
                "Research: {0}. {1} public source(s), {2} note(s). "
                "Conclusion: {3} Report: {4}".format(
                    self.topic, len(self.sources), len(self.claims),
                    short, md_path))
            memory_id = memory.safe_add(
                note_text[:900], kind="note", source="research")
            if memory_id:
                report["memory_id"] = memory_id
                self.emit("Memory note saved: #{0}".format(memory_id))
        return report


def run(topic, deep=False, sources=None, searcher=None, reader=None,
        osint_runner=None, stream=None, robots_checker=None, host_delay=None,
        max_per_host=None, sleeper=None, save=True, report_dir=None):
    """Run deep research and return the report dict."""
    session = Research(
        topic, deep=deep, sources=sources, searcher=searcher, reader=reader,
        osint_runner=osint_runner, stream=stream,
        robots_checker=robots_checker, host_delay=host_delay,
        max_per_host=max_per_host, sleeper=sleeper, save=save,
        report_dir=report_dir)
    return session.execute()

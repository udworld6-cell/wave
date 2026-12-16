"""Phase 15 free OSINT add-ons for WAVE.

- theHarvester free sources: subdomains and hosts (no API key).
- SpiderFoot free modules: light public-record checks on top of Phase 14.
- Self-check username/email: only the user's own values in `config.SELF`.
  A value that is not in the self list is refused in code. The user is asked
  one question before any check starts.

Only public pages are read. CAPTCHA/login pages are left alone, never solved.
"""

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config, console, osint, research
from .third_party.spiderfoot import modules as sf_modules
from .third_party.theharvester import sources as th_sources

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
_STREAM = {"callback": None}
_LAST = {"result": None}

# Small local site list. The check pattern follows SpiderFoot sfp_accounts
# (MIT): a public profile URL is probed and the status/markers decide.
USERNAME_SITES = (
    {"name": "GitHub", "category": "Code",
     "url": "https://github.com/{username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("not found",)},
    {"name": "GitLab", "category": "Code",
     "url": "https://gitlab.com/{username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("page not found",)},
    {"name": "Reddit", "category": "Community",
     "url": "https://www.reddit.com/user/{username}/",
     "probe_url": "https://www.reddit.com/user/{username}/about.json",
     "not_found_status": (404, 410),
     "not_found_markers": ("not found",)},
    {"name": "Keybase", "category": "Identity",
     "url": "https://keybase.io/{username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("not found",)},
    {"name": "Dev.to", "category": "Writing",
     "url": "https://dev.to/{username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("not found",)},
    {"name": "Hacker News", "category": "Community",
     "url": "https://news.ycombinator.com/user?id={username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("no such user",)},
    {"name": "Medium", "category": "Writing",
     "url": "https://medium.com/@{username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("not found",)},
    {"name": "Mastodon", "category": "Social",
     "url": "https://mastodon.social/@{username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("not found",)},
    {"name": "About.me", "category": "Profile",
     "url": "https://about.me/{username}",
     "not_found_status": (404, 410),
     "not_found_markers": ("not found",)},
    {"name": "Instagram", "category": "Social",
     "url": "https://www.instagram.com/{username}/",
     "not_found_status": (404, 410),
     "not_found_markers": ("page not found",)},
)


def set_stream(func):
    """GUI hook: one live progress line at a time."""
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


def latest_result():
    return _LAST.get("result")


def _store(result):
    _LAST["result"] = result
    return result


# --------------------------------------------------------------- options
def parse_options(argument, limit_default=None, limit_max=None):
    """Parse `--limit N --delay N --timeout N --json --confirm` + words."""
    try:
        default_limit = int(
            limit_default if limit_default is not None
            else getattr(config, "OSINT_HARVEST_LIMIT", 50))
        maximum = int(
            limit_max if limit_max is not None
            else getattr(config, "OSINT_HARVEST_MAX_LIMIT", 500))
    except (TypeError, ValueError):
        default_limit, maximum = 50, 500
    options = {
        "limit": default_limit,
        "delay": float(getattr(config, "OSINT_DELAY", 0.5)),
        "timeout": float(getattr(config, "OSINT_TIMEOUT", 8)),
        "json": False,
        "confirm": False,
    }
    tokens = str(argument or "").split()
    words = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--json":
            options["json"] = True
        elif token == "--confirm":
            options["confirm"] = True
        elif token in ("--limit", "--delay", "--timeout"):
            index += 1
            if index >= len(tokens):
                raise osint.OsintError(
                    "{0} ke baad number do, UD sir.".format(token),
                    fix="osint subdomains example.com --limit 20")
            value = tokens[index]
            _set_option(options, token, value, maximum)
        elif token.startswith(("--limit=", "--delay=", "--timeout=")):
            key, value = token.split("=", 1)
            _set_option(options, key, value, maximum)
        elif token.startswith("--"):
            raise osint.OsintError(
                "Ye option WAVE nahi jaanta: {0}".format(token),
                fix="Options: --limit N --delay N --timeout N --json")
        else:
            words.append(token)
        index += 1
    return words, options


def _set_option(options, key, value, maximum):
    name = key.lstrip("-")
    try:
        if name == "limit":
            number = int(value)
            if number < 1:
                raise ValueError("limit")
            options["limit"] = max(1, min(number, maximum))
        elif name == "delay":
            number = float(value)
            if number < 0:
                raise ValueError("delay")
            options["delay"] = max(0.0, min(number, 10.0))
        elif name == "timeout":
            number = float(value)
            if number <= 0:
                raise ValueError("timeout")
            options["timeout"] = max(1.0, min(number, 60.0))
    except (TypeError, ValueError):
        raise osint.OsintError(
            "{0} galat hai, UD sir. Positive number do.".format(key),
            fix="Options: --limit 20 --delay 0.5 --timeout 8")


# ----------------------------------------------------- theHarvester sources
def _stream_or_default(stream):
    if stream is not None:
        return stream
    return lambda line: _emit(line)


def run_subdomains(domain, limit=None, delay=None, timeout=None, stream=None,
                   fetcher=None, lookup=None, sleeper=None):
    """`osint subdomains <domain>` using free theHarvester sources."""
    domain = osint.normalise_domain(domain)
    limit = int(limit if limit is not None else
                getattr(config, "OSINT_HARVEST_LIMIT", 50))
    delay = float(delay if delay is not None else
                  getattr(config, "OSINT_DELAY", 0.5))
    timeout = float(timeout if timeout is not None else
                    getattr(config, "OSINT_TIMEOUT", 8))
    emit = _stream_or_default(stream)
    try:
        result = th_sources.run_harvest(
            domain, mode="subdomains", limit=limit, delay=delay,
            timeout=timeout, fetcher=fetcher, lookup=lookup,
            sleeper=sleeper, stream=emit)
    except th_sources.SourceError as exc:
        raise osint.OsintError(str(exc), fix=exc.fix)
    result["kind"] = "osint-subdomains"
    return _store(result)


def run_harvest(domain, limit=None, delay=None, timeout=None, stream=None,
                fetcher=None, lookup=None, searcher=None, sleeper=None,
                modules=True, module_deps=None):
    """`osint harvest <domain>`: subdomains + pages + free modules."""
    domain = osint.normalise_domain(domain)
    limit = int(limit if limit is not None else
                getattr(config, "OSINT_HARVEST_LIMIT", 50))
    delay = float(delay if delay is not None else
                  getattr(config, "OSINT_DELAY", 0.5))
    timeout = float(timeout if timeout is not None else
                    getattr(config, "OSINT_TIMEOUT", 8))
    emit = _stream_or_default(stream)
    choose = searcher or research.default_search
    try:
        result = th_sources.run_harvest(
            domain, mode="harvest", limit=limit, delay=delay,
            timeout=timeout, fetcher=fetcher, lookup=lookup,
            searcher=choose, sleeper=sleeper, stream=emit)
    except th_sources.SourceError as exc:
        raise osint.OsintError(str(exc), fix=exc.fix)
    result["kind"] = "osint-harvest"
    result["modules"] = {}
    if modules:
        deps = dict(module_deps or {})
        deps.setdefault("dns_data", _dns_from_sources(result))
        try:
            found = sf_modules.run_free_modules(
                domain, timeout=timeout, limit=min(limit, 10),
                emit=emit, **deps)
            result["modules"] = found.get("modules") or {}
        except Exception as exc:
            result["modules"] = {
                "error": {"module": "spiderfoot", "status": "error",
                          "data": {}, "link": "https://{0}/".format(domain),
                          "error": str(exc)}
            }
    return _store(result)


def _dns_from_sources(result):
    for source in result.get("sources") or []:
        if source.get("name") == "dns" and source.get("records") is not None:
            return {"records": source.get("records") or {},
                    "link": source.get("link") or ""}
    return None


# --------------------------------------------------------------- self-check
def _normalise_self(value, kind):
    raw = str(value or "").strip()
    if kind == "username":
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,63}$", raw):
            raise osint.OsintError(
                "Username theek nahi lagta, UD sir.",
                fix="osint self check-username tumhara_username")
        return raw.lower()
    email = raw.lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise osint.OsintError(
            "Email theek nahi lagta, UD sir.",
            fix="osint self check-email tumhara@email.com")
    return email


def _self_values(self_list=None):
    values = config.SELF if self_list is None else self_list
    if isinstance(values, str):
        values = [values]
    out = set()
    for item in values or []:
        text = str(item or "").strip().lower()
        if text:
            out.add(text)
    return out


def _ask_self(question):
    try:
        answer = input(question)
    except (EOFError, KeyboardInterrupt):
        return False
    return str(answer or "").strip().lower() in (
        "yes", "y", "haan", "ha", "1", "true")


def check_self_allowed(value, kind, self_list=None, confirm=None,
                       confirmed=False, stream=None):
    """Strict code rule: only the user's own username/email may be checked."""
    normalized = _normalise_self(value, kind)
    if normalized not in _self_values(self_list):
        raise osint.OsintError(
            "Nahi, UD sir. WAVE sirf apna data (self-check) check karta hai, "
            "doosre ka nahi. Pehle apna {0} config.SELF list me daalo.".format(
                kind),
            fix='wave/config.py me SELF = ["tumhara_{0}"]'.format(kind))
    if not confirmed:
        ask = confirm or _ask_self
        question = "Ye tumhara apna {0} hai: {1}? (yes/no): ".format(
            kind, normalized)
        try:
            allowed = bool(ask(question))
        except (EOFError, KeyboardInterrupt):
            allowed = False
        if not allowed:
            raise osint.OsintError(
                "Cancel, UD sir. Sirf apna data (self-check), doosre ka nahi.",
                fix="Apna username/email config.SELF list me daalo.")
    return normalized


def probe_http(url, timeout=8):
    """One public GET. No cookies, no login, no key. Never solves CAPTCHA."""
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            body = reply.read(200000).decode("utf-8", "replace")
            return {
                "status": getattr(reply, "status", None) or reply.getcode(),
                "text": body,
                "url": reply.geturl() or url,
                "error": "",
            }
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(100000).decode("utf-8", "replace")
        except Exception:
            body = ""
        return {"status": exc.code, "text": body, "url": url,
                "error": "HTTP {0}".format(exc.code)}
    except Exception as exc:
        return {"status": 0, "text": "", "url": url, "error": str(exc)}


BLOCK_MARKERS = (
    "captcha", "recaptcha", "hcaptcha", "verify you are human",
    "are you a robot", "access denied", "temporarily blocked",
    "too many requests", "rate limit", "login required", "please sign in",
    "sign in to continue", "log in to view", "create an account to continue",
)


def _classify(site, probe):
    status_code = int((probe or {}).get("status") or 0)
    text = str((probe or {}).get("text") or "")
    lowered = text[:12000].lower()
    error = str((probe or {}).get("error") or "")
    if any(marker in lowered for marker in BLOCK_MARKERS) or \
            status_code == 429:
        return "blocked", "CAPTCHA/login page; chhod diya", error
    if site.get("json_key"):
        try:
            data = json.loads(text)
        except ValueError:
            if status_code in (404, 410):
                return "not found", "Public page ne not found diya", error
            return "unknown", "Public jawab JSON me nahi tha", error
        value = data.get(site["json_key"]) if isinstance(data, dict) else None
        if value:
            return "found", "Public account signal mila", ""
        return "not found", "Public account signal nahi mila", ""
    if status_code in tuple(site.get("not_found_status") or (404, 410)):
        return "not found", "Public page ne 404/410 diya", error
    if status_code in (401, 403):
        return "blocked", "Site ne public page block kiya", error
    if status_code in (200, 301, 302):
        found_markers = tuple(site.get("found_markers") or ())
        not_found_markers = tuple(site.get("not_found_markers") or ())
        if found_markers:
            if any(marker in lowered for marker in found_markers):
                return "found", "Public account signal mila", ""
            if any(marker in lowered for marker in not_found_markers):
                return "not found", "Public page ne not-found marker diya", ""
            return "unknown", "Public page ka jawab clear nahi tha", ""
        if any(marker in lowered for marker in not_found_markers):
            return "not found", "Public page ne not-found marker diya", ""
        return "found", "Public profile page mila", ""
    if any(marker in lowered for marker in
           site.get("not_found_markers") or ()):
        return "not found", "Public page ne not-found marker diya", error
    if status_code == 0:
        return "unknown", "Network error", error
    return "unknown", "Public page ka jawab clear nahi tha", error


def _probe_sites(sites, value, limit, delay, timeout, probe, sleeper,
                 emit):
    results = []
    sleep = sleeper or time.sleep
    ask = probe or probe_http
    for index, site in enumerate(sites[:limit]):
        if index and delay > 0:
            sleep(delay)
        pattern = site.get("probe_url") or site.get("url")
        url = pattern.format(username=value, email=value)
        link = (site.get("link") or site.get("url")).format(
            username=value, email=value)
        emit("Check: {0} — {1}".format(site.get("name"), link))
        try:
            raw = ask(url, timeout)
        except Exception as exc:
            raw = {"status": 0, "text": "", "url": url, "error": str(exc)}
        status, note, error = _classify(site, raw)
        if status == "blocked":
            emit("CAPTCHA/login page mila: {0}, solve nahi karunga, "
                 "aage badh raha hoon".format(site.get("name")))
        results.append({
            "site": site.get("name"),
            "category": site.get("category"),
            "status": status,
            "note": note,
            "link": link,
            "http": int((raw or {}).get("status") or 0),
            "error": error,
        })
        emit("{0}: {1} — {2}".format(site.get("name"), status, link))
    return results


def _self_summary(kind, key, value, results, limit):
    found = [item for item in results if item["status"] == "found"]
    not_found = [item for item in results
                 if item["status"] == "not found"]
    blocked = [item for item in results if item["status"] == "blocked"]
    unknown = [item for item in results if item["status"] == "unknown"]
    return {
        "kind": kind,
        key: value,
        "checked": len(results),
        "limit": limit,
        "results": results,
        "found": found,
        "found_count": len(found),
        "not_found_count": len(not_found),
        "blocked_count": len(blocked),
        "unknown_count": len(unknown),
    }


def _email_sites(email):
    digest = hashlib.md5(email.strip().lower().encode("utf-8")).hexdigest()
    gravatar = "https://en.gravatar.com/{0}.json".format(digest)
    keybase = ("https://keybase.io/_/api/1.0/user/lookup.json?emails="
               + urllib.parse.quote(email))
    github = ("https://github.com/signup_check/email?value="
              + urllib.parse.quote(email))
    return (
        {"name": "Gravatar", "category": "Public profile",
         "url": gravatar, "not_found_status": (404, 410)},
        {"name": "Keybase", "category": "Public account",
         "url": keybase, "json_key": "them"},
        {"name": "GitHub signup", "category": "Public signup check",
         "url": github, "link": "https://github.com/signup",
         "not_found_status": (404, 410),
         "found_markers": ("already taken", "not available",
                           "isn't available", "is not available",
                           "unavailable"),
         "not_found_markers": ("available",)},
    )


def run_self_username(username, self_list=None, confirm=None,
                      confirmed=False, limit=None, delay=None, timeout=None,
                      stream=None, probe=None, sleeper=None):
    value = check_self_allowed(
        username, "username", self_list=self_list, confirm=confirm,
        confirmed=confirmed, stream=stream)
    try:
        limit = int(limit if limit is not None else
                    getattr(config, "OSINT_SELF_LIMIT", 10))
    except (TypeError, ValueError):
        limit = 10
    maximum = int(getattr(config, "OSINT_SELF_MAX_LIMIT", 100))
    limit = max(1, min(limit, maximum, len(USERNAME_SITES)))
    delay = float(delay if delay is not None else
                  getattr(config, "OSINT_SELF_DELAY", 0.3))
    timeout = float(timeout if timeout is not None else
                    getattr(config, "OSINT_TIMEOUT", 8))
    emit = _stream_or_default(stream)
    emit("Self-check username: {0} (sirf apna data)".format(value))
    results = _probe_sites(USERNAME_SITES, value, limit, delay, timeout,
                           probe, sleeper, emit)
    result = _self_summary("self-username", "username", value, results,
                           limit)
    return _store(result)


def run_self_email(email, self_list=None, confirm=None, confirmed=False,
                   limit=None, delay=None, timeout=None, stream=None,
                   probe=None, sleeper=None):
    value = check_self_allowed(
        email, "email", self_list=self_list, confirm=confirm,
        confirmed=confirmed, stream=stream)
    sites = _email_sites(value)
    try:
        limit = int(limit if limit is not None else
                    getattr(config, "OSINT_SELF_LIMIT", 10))
    except (TypeError, ValueError):
        limit = 10
    maximum = int(getattr(config, "OSINT_SELF_MAX_LIMIT", 100))
    limit = max(1, min(limit, maximum, len(sites)))
    delay = float(delay if delay is not None else
                  getattr(config, "OSINT_SELF_DELAY", 0.3))
    timeout = float(timeout if timeout is not None else
                    getattr(config, "OSINT_TIMEOUT", 8))
    emit = _stream_or_default(stream)
    emit("Self-check email: {0} (sirf apna data)".format(value))
    results = _probe_sites(sites, value, limit, delay, timeout, probe,
                           sleeper, emit)
    result = _self_summary("self-email", "email", value, results, limit)
    return _store(result)


# ---------------------------------------------------------------- formatting
def format_subdomains(result):
    lines = [
        "OSINT subdomains: {0}".format(result.get("domain")),
        "Free sources: {0}".format(", ".join(th_sources.free_sources())),
    ]
    for source in result.get("sources") or []:
        lines.append(
            "- {0}: {1}, {2} host(s), {3} IP(s) — {4}".format(
                source.get("name"), source.get("status"),
                len(source.get("hosts") or []),
                len(source.get("ips") or []), source.get("link")))
        if source.get("error"):
            lines.append("  Error: {0}".format(source.get("error")))
    lines.append("")
    hosts = result.get("hosts") or []
    if hosts:
        lines.append("Hosts:")
        for item in hosts:
            lines.append("  {0} — {1} — {2}".format(
                item.get("host"), ", ".join(item.get("sources") or []),
                item.get("link")))
    else:
        lines.append("Koi subdomain nahi mila (not found).")
    ips = result.get("ips") or []
    if ips:
        lines.append("IPs:")
        for item in ips:
            lines.append("  {0} — {1} — {2}".format(
                item.get("ip"), ", ".join(item.get("sources") or []),
                item.get("link")))
    lines.append("Found: {0} host(s), {1} IP(s).".format(
        len(hosts), len(ips)))
    return "\n".join(lines)


def format_self(result):
    kind = result.get("kind") or "self-username"
    key = "email" if kind == "self-email" else "username"
    label = "email" if key == "email" else "username"
    lines = [
        "Self-check {0}: {1}".format(label, result.get(key)),
        "Checked: {0} site(s)".format(result.get("checked")),
    ]
    for item in result.get("results") or []:
        lines.append("  {0}: {1} — {2}".format(
            item.get("site"), item.get("status"), item.get("link")))
    lines.append("Found: {0} site(s); not found: {1}; blocked: {2}; "
                 "unknown: {3}.".format(
                     result.get("found_count", 0),
                     result.get("not_found_count", 0),
                     result.get("blocked_count", 0),
                     result.get("unknown_count", 0)))
    return "\n".join(lines)


def format_harvest(result):
    lines = [format_subdomains(result)]
    pages = result.get("pages") or []
    lines.append("")
    lines.append("Public pages: {0}".format(len(pages)))
    for page in pages:
        lines.append("  {0} — {1}".format(page.get("title"),
                                          page.get("link")))
    modules = result.get("modules") or {}
    if modules:
        lines.append("")
        lines.append("SpiderFoot free modules:")
        for name in sorted(modules):
            item = modules[name]
            lines.append("  {0}: {1} — {2}".format(
                name, item.get("status"), item.get("link")))
            if item.get("error"):
                lines.append("    Error: {0}".format(item.get("error")))
    return "\n".join(lines)


def format_result(result):
    kind = (result or {}).get("kind") or ""
    if kind in ("self-username", "self-email"):
        return format_self(result)
    if kind == "osint-harvest" or "modules" in (result or {}):
        return format_harvest(result)
    return format_subdomains(result)


def to_json(result):
    return json.dumps(result, indent=2, ensure_ascii=False)

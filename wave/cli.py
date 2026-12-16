"""The WAVE command prompt, banner and commands."""

import re
import shlex
import sys
import time

from . import (
    actionlog,
    agent,
    agents,
    auth,
    browser,
    browser_setup,
    checkpoints,
    clipboard,
    coder,
    config,
    gods_eye,
    console,
    dev,
    github,
    inspector,
    keys_check,
    mcp,
    memory,
    mobile,
    notify,
    osint,
    osint_addons,
    pc,
    pc_control,
    research,
    risk,
    rules,
    providers,
    selfupdate,
    session,
    store,
    trash,
    usage,
    vault,
    voice,
    web,
    web_control,
)
from .tools import all_tools, get as get_tool

BANNER_LINES = [
    "W A V E   \U0001F30A",
    "personal agent  \u2022  phase 22",
]
PLAIN_BANNER_LINES = [
    "== W A V E ==",
    "personal agent  -  phase 22",
]
WAVE_MARK = "\U0001F30A"
PLAIN_MARK = "~"

# The WAVE password lives in wave.session, in memory only.


prepare_output = console.prepare_output
_encodable = console.encodable
say = console.say
mark = console.mark


def banner():
    lines = BANNER_LINES if _encodable("".join(BANNER_LINES)) else PLAIN_BANNER_LINES
    say("")
    for line in lines:
        say("  " + line)
    say("")


def greeting(data):
    user = data.get("user", {})
    title = user.get("call_me") or config.USER_TITLE
    say("Namaste {0}! {1} WAVE is ready.".format(title, mark()))
    say("Type `help` to see the commands.")


def report_error(exc):
    say("")
    say(str(exc))
    fix = getattr(exc, "fix", None)
    if fix:
        say("Fix: {0}".format(fix))


def _safe_text(text, secret=None, limit=1600):
    """Hide the key, if the provider echoed it, and trim the text."""
    text = (text or "").strip()
    if secret:
        text = text.replace(secret, "[hidden]")
    if len(text) > limit:
        text = text[:limit] + " ..."
    return text


def _vault():
    return session.vault()


def _current_ai(data):
    ai = data.get("ai") or {}
    return ai.get("provider"), ai.get("model")


def _key_for(provider):
    """Open the vault and return (key, model_from_vault)."""
    v = _vault().open()
    return v.key(provider), (v.meta(provider) or {}).get("model")


# ---------------------------------------------------------------- basics
def cmd_help(_argument, _data):
    say("")
    say("Commands:")
    say("  help     show this list")
    say("  gui      open the JARVIS orange/black GUI")
    say("  whoami   show your name and date of birth")
    say("  passwd   change the password")
    say("  browser  show or set the browser engine")
    say("  setup    install or repair the browser engine")
    say("  api      add, list, remove or test an API key")
    say("  model    show or set the provider and model")
    say("  ask      ask one question")
    say("  chat     talk to WAVE line by line")
    say("  keys     self-check: no plain key in data/")
    say("  web      search/read, ya Chromium control: `web open/read/click/type/press/screenshot`")
    say("  site     site list / site add <name> <url> / site remove <name>")
    say("  session  saved sign-in sessions: session list / session forget <site>")
    say("  voice    free/local awaaz: voice listen, wake on|off, tts on|off, setup, mics")
    say("  clip     clipboard: clip get | clip set <text> (secret refuse)")
    say("  notify   PC notification: notify <text> | notify on|off|status")
    say("  usage    local kharch/token tracker: usage | usage today | usage reset")
    say("  agents   multi-agent helpers: agents <task> | agents status (2-4 parallel)")
    say("  mobile   mobile link (GUI live view): mobile on | mobile off | mobile status")
    say("  github   login, status, list, clone, pull, diff, fix")
    say("  new      make a website, game or app in a folder you name")
    say("  preview  start a local server for a web project")
    say("  run      detect the project type and run it")
    say("  build    dist for web, exe for Windows, APK for Android")
    say("  update   stage, test and install a new WAVE (--status, --clean)")
    say("  rollback go back to the last backup")
    say("  memory   local memory: stats, list, search, add, forget, export, clear")
    say("  inspect  App Inspector: APK, EXE, IPA, JAR, ELF, Mach-O, JS/Electron, folder, website, zip")
    say("  gods-eye God's Eye View: free quakes, weather, sats, webcams, flights")
    say("  pc       PC control: mouse, keyboard, screenshot, windows, look, stop")
    say("  autostart  on/off/status (default OFF; sirf aap on karo)")
    say("  act      Act mode on: WAVE files edit aur commands chala sakta hai")
    say("  plan     wapas Plan mode: sirf padho, sawal poochho, plan likho")
    say("  auto     auto-approve ON/OFF (default OFF, warning ke saath)")
    say("  work     workspace folder dikhao ya set karo: work <folder>")
    say("  checkpoints  shadow checkpoints list (restore <id>, clear)")
    say("  undo     last file-changing step wapas: undo [n]")
    say("  rules    WAVE.md / AGENTS.md / global rules dikhao")
    say("  mcp      MCP servers: list, add, remove, test")
    say("  research Deep Research: research <topic> [--deep] [--sources N]")
    say("  osint    public records: whois, dns, headers, cert, robots, sitemap")
    say("  osint subdomains <domain>  free subdomains (crt.sh, certspotter, DNS, search)")
    say("  osint harvest <domain>     subdomains + public pages + free SpiderFoot modules")
    say("  osint self check-username <username>  apna public profile check")
    say("  osint self check-email <email>        apna public account check")
    say("  trash    list deleted items, or `trash restore <id>`")
    say("  log      show the last actions")
    say("  version  show the WAVE version")
    say("  exit     close WAVE")
    say("")
    say("In the GUI: /help  /settings  /browser  /memory  /inspect  /act  /plan")
    say("            /auto on|off  /work <folder>  /rules  /checkpoints  /undo")
    say("            /model  /mcp  /research  /osint  /gui  /cli  /exit")
    tools = all_tools()
    if tools:
        say("")
        say("Tools:")
        for tool in tools:
            say("  {0:<8} {1}".format(tool.name, tool.description))
    say("")
    return ""


def cmd_whoami(_argument, data):
    user = data.get("user", {})
    say("")
    say("You are {0}.".format(user.get("call_me") or config.USER_TITLE))
    say("Name: {0}".format(user.get("name") or config.USER_NAME))
    dob = user.get("dob") or config.USER_DOB
    if dob:
        say("DOB: {0}".format(dob))
    say("")
    return ""


def cmd_passwd(_argument, data):
    try:
        new_password = auth.change_password(data)
    except auth.LockedOut as exc:
        say("Locked for {0} seconds. Please wait, UD sir.".format(exc.seconds))
        return 1
    except auth.AuthError as exc:
        say("Cannot change the password: {0}".format(exc))
        return 1
    if new_password:
        session.set_password(new_password)
    return 0


def cmd_version(_argument, _data):
    say("WAVE version {0}".format(config.APP_VERSION))
    return ""


def cmd_gui(_argument, _data):
    """`gui` inside the CLI: start the GUI, or say it comes next."""
    from . import gui
    if not gui.has_gui():
        say(gui.NEXT_UPDATE_MESSAGE)
        return 0
    return gui.run_gui("")


def cmd_browser(argument, data):
    """`browser` shows the setting. `browser auto|chromium` saves it."""
    browser_data = data.setdefault("browser", {})
    current = browser_data.get("engine") or config.DEFAULT_ENGINE
    choice = (argument or "").strip().lower()

    if not choice:
        say("")
        say("Browser setting: {0}".format(current))
        channel, path = browser.find_system_browser()
        if channel:
            say("Chrome/Edge on this PC: {0}".format(channel))
        else:
            say("Chrome/Edge on this PC: nahi mila")
        say("")
        say("auto      = use Chrome or Edge already on this PC")
        say("chromium  = use Playwright's own Chromium (default)")
        say("")
        say("Change: python -m wave browser auto   |   "
            "python -m wave browser chromium")
        say("")
        return 0

    if choice not in config.BROWSER_ENGINES:
        say("Sirf `auto` ya `chromium` chalta hai, UD sir.")
        say("Example: python -m wave browser chromium")
        return 2

    browser_data["engine"] = choice
    store.save(data)
    say("Browser setting saved: {0}".format(choice))
    if choice == "chromium":
        say("Chromium download chahiye to: python -m wave setup")
    elif not browser.find_system_channel():
        say("Chrome/Edge is PC par nahi mila.")
        say("WAVE Chromium download kar sakta hai: python -m wave setup")
    return 0


def cmd_setup(_argument, data):
    try:
        ok = browser_setup.run_setup(data)
    except browser.BrowserError as exc:
        report_error(exc)
        return 1
    except Exception as exc:  # Never show a traceback.
        say("Setup me problem hui, UD sir: {0}".format(exc))
        say("Fix: python -m wave setup")
        return 1
    return 0 if ok else 1


def cmd_exit(_argument, _data):
    return "exit"


# ------------------------------------------------------------- api keys
def cmd_api(argument, data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""

    if sub == "add":
        return api_add(data, rest or None)
    if sub == "list":
        return api_list()
    if sub == "remove":
        return api_remove(rest)
    if sub == "test":
        return api_test(rest, data)

    say("")
    say("API key ke commands, UD sir:")
    say("  api add              ek key save karo (screen par nahi dikhegi)")
    say("  api list             saved keys, masked")
    say("  api remove <name>    ek key hatao")
    say("  api test <name>      ek chhota real call")
    say("")
    say("Providers: {0}".format(", ".join(providers.names())))
    say("")
    return 0


def api_add(data, name=None):
    say("")
    say("Providers: {0}".format(", ".join(providers.names())))
    if name:
        name = name.strip().lower()
    else:
        try:
            name = input("Provider: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            say("")
            say("Cancel, UD sir. Kuch save nahi hua.")
            return 1
    provider_class = providers.get(name)
    if name == "ollama":
        model = providers.defaults("ollama")[0]
        ai = data.setdefault("ai", {"provider": None, "model": None})
        ai["provider"] = "ollama"
        ai["model"] = model
        store.save(data)
        say("Ollama local hai, key nahi chahiye. Model set: ollama / {0}".format(
            model))
        return 0

    say("Key paste karo. Screen par nahi dikhegi.")
    try:
        key = auth._ask("Key: ").strip().strip("'\"")
    except (EOFError, KeyboardInterrupt):
        say("")
        say("Cancel, UD sir. Kuch save nahi hua.")
        return 1
    if not key:
        say("Khali key save nahi hoti.")
        return 1

    default_model = provider_class.default_models[0]
    try:
        model = input("Model [{0}]: ".format(default_model)).strip()
    except (EOFError, KeyboardInterrupt):
        model = ""
    model = model or default_model

    v = _vault().open()
    v.add(name, key, model)

    ai = data.setdefault("ai", {"provider": None, "model": None})
    ai["provider"] = name
    ai["model"] = model
    store.save(data)

    say("")
    say("Saved: {0}  key {1}  model {2}".format(name, vault.mask(key), model))
    say("Test: python -m wave api test {0}".format(name))
    if name in providers.SIGNUP:
        say("Nayi key: {0}".format(providers.SIGNUP[name]))
    return 0


def api_list():
    v = _vault().open()
    names = v.providers()
    if not names:
        say("")
        say("Koi key save nahi hai, UD sir.")
        say("Fix: python -m wave api add")
        return 0
    say("")
    say("{0:<12} {1:<26} {2:<14} {3}".format(
        "provider", "model", "key", "added"))
    for name in names:
        meta = v.meta(name)
        say("{0:<12} {1:<26} {2:<14} {3}".format(
            name,
            (meta.get("model") or "-")[:26],
            v.masked(name),
            meta.get("added") or "-",
        ))
    say("")
    return 0


def api_remove(argument):
    name = (argument or "").split()[0].lower() if (argument or "").strip() else ""
    if not name:
        say("Naam do: python -m wave api remove gemini")
        return 2
    v = _vault().open()
    if not v.has(name):
        say("{0} ki key save nahi hai.".format(name))
        return 1
    v.remove(name)
    say("Key hata di: {0}".format(name))
    return 0


def api_test(argument, data):
    name = (argument or "").split()[0].lower() if (argument or "").strip() else ""
    current, current_model = _current_ai(data)
    if not name:
        name = current
    if not name:
        say("Provider ka naam do: python -m wave api test gemini")
        return 2
    providers.get(name)  # Unknown provider raises a clean message.
    if name == "ollama":
        model = current_model if current == name and current_model \
            else providers.defaults(name)[0]
        say("Local Ollama par ek chhota call ja raha hai...")
        reply = agent.Agent(name, model, "ollama").test()
        say("OK, Ollama chal raha hai. Model: {0}".format(model))
        say("Reply: {0}".format(_safe_text(reply, "ollama", 120)))
        return 0

    v = _vault().open()
    if not v.has(name):
        say("{0} ki key save nahi hai, UD sir.".format(name))
        say("Fix: python -m wave api add")
        return 1

    model = current_model if current == name and current_model else \
        (v.meta(name).get("model") or providers.defaults(name)[0])
    key = v.key(name)
    say("Ek chhota call ja raha hai {0} par...".format(name))
    reply = agent.Agent(name, model, key).test()
    say("OK, key kaam kar rahi hai. Model: {0}".format(model))
    say("Reply: {0}".format(_safe_text(reply, key, 120)))
    return 0


# ----------------------------------------------------------- model, ask
def cmd_model(argument, data):
    ai = data.setdefault("ai", {"provider": None, "model": None})
    parts = (argument or "").split(None, 1)

    if not parts:
        provider, model = ai.get("provider"), ai.get("model")
        say("")
        if provider:
            say("Provider: {0}".format(provider))
            say("Model: {0}".format(model or providers.defaults(provider)[0]))
            if provider == "ollama":
                from .providers.ollama import Ollama
                say("Key: nahi chahiye (local Ollama)")
                say("Endpoint: {0}".format(Ollama("ollama").base_url))
            else:
                try:
                    v = _vault().open()
                    if v.has(provider):
                        say("Key: {0} (masked)".format(v.masked(provider)))
                    else:
                        say("Key: nahi hai -> python -m wave api add")
                except vault.VaultError:
                    say("Key: vault nahi khula")
        else:
            say("Provider set nahi hai, UD sir.")
            say("Fix: python -m wave api add")
        say("")
        say("Set: python -m wave model <provider> <model>")
        say("Default models:")
        for name in providers.names():
            say("  {0:<12} {1}".format(
                name, ", ".join(providers.defaults(name))))
        say("")
        return 0

    name = parts[0].strip().lower()
    if name not in providers.names():
        say("Ye provider nahi hai: {0}".format(name))
        say("Fix: python -m wave model gemini gemini-2.0-flash")
        return 2
    model = parts[1].strip() if len(parts) > 1 else providers.defaults(name)[0]
    if not model:
        say("Model ka naam khali nahi ho sakta.")
        return 2

    ai["provider"] = name
    ai["model"] = model
    store.save(data)

    has_key = False
    try:
        v = _vault().open()
        has_key = v.has(name)
        if has_key:
            v.set_model(name, model)
    except vault.VaultError:
        pass

    say("Model set: {0} / {1}".format(name, model))
    if name == "ollama":
        from .providers.ollama import Ollama
        say("Local endpoint: {0}".format(Ollama("ollama").base_url))
        say("Doosra URL chahiye to WAVE_OLLAMA_URL environment variable set karo.")
    elif not has_key:
        say("Key abhi nahi hai. Fix: python -m wave api add")
    return 0


def cmd_ask(argument, data):
    text = (argument or "").strip()
    if not text:
        say('Sawal do, jaise: python -m wave ask "delhi me mausam?"')
        return 2
    return _answer(data, text)


def _answer(data, text, history=None):
    provider, model = _current_ai(data)
    if not provider:
        say("")
        say("Provider set nahi hai, UD sir. Pehle key add karo.")
        say("Fix: python -m wave api add")
        return 1
    if not model:
        model = providers.defaults(provider)[0]

    if provider == "ollama":
        key = "ollama"
        try:
            v = _vault().open()
            if v.has(provider):
                key = v.key(provider)
        except Exception:
            key = "ollama"
    else:
        v = _vault().open()
        if not v.has(provider):
            say("")
            say("{0} ki key nahi hai, UD sir.".format(provider))
            say("Fix: python -m wave api add")
            return 1
        key = v.key(provider)
    context = ""
    try:
        context = memory.context_for(text)
    except Exception:
        context = ""
    answer, _history = agent.Agent(provider, model, key).run(
        text, history, memory_context=context)
    say("")
    say(_safe_text(answer, key))
    say("")
    return 0


def cmd_chat(_argument, data):
    provider, model = _current_ai(data)
    if not provider:
        say("Provider set nahi hai, UD sir.")
        say("Fix: python -m wave api add")
        return 1
    if not model:
        model = providers.defaults(provider)[0]

    if provider == "ollama":
        key = "ollama"
        try:
            v = _vault().open()
            if v.has(provider):
                key = v.key(provider)
        except Exception:
            key = "ollama"
    else:
        v = _vault().open()
        if not v.has(provider):
            say("{0} ki key nahi hai, UD sir.".format(provider))
            say("Fix: python -m wave api add")
            return 1
        key = v.key(provider)
    bot = agent.Agent(provider, model, key)
    history = []

    say("")
    say("Chat mode, UD sir ({0} / {1}).".format(provider, model))
    say("`exit` likho to bahar. Ctrl+C bhi chalega.")
    say("")
    while True:
        try:
            line = input("UD sir > ")
        except (EOFError, KeyboardInterrupt):
            say("")
            say("Chat band. WAVE yahin hai.")
            return 0
        line = line.strip()
        if not line:
            continue
        if line.lower() in ("exit", "quit", "bye"):
            say("Chat band. WAVE yahin hai.")
            return 0
        context = ""
        try:
            context = memory.context_for(line)
        except Exception:
            context = ""
        try:
            answer, history = bot.run(line, history, memory_context=context)
        except providers.ProviderError as exc:
            report_error(exc)
            return 1
        answer = _safe_text(answer, key)
        say("")
        say("WAVE: {0}".format(answer))
        say("")
        if len(history) > 40:
            for index in range(len(history) - 1, -1, -1):
                if history[index].get("role") == "user":
                    history = history[index:]
                    break


def _parse_fix(rest):
    if "::" in rest:
        repo, task = rest.split("::", 1)
    else:
        bits = rest.split(None, 1)
        repo = bits[0] if bits else ""
        task = bits[1] if len(bits) > 1 else ""
    return repo.strip(), task.strip()


def cmd_github(argument, data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""

    try:
        if sub == "login":
            return github_login()
        if sub == "status":
            return github_status()
        if sub == "logout":
            return github_logout()
        if sub == "list":
            return github_list_repos()
        if sub == "clone":
            bits = rest.split(None, 1)
            if not bits:
                say("Repo do: python -m wave github clone octocat/Hello-World")
                return 2
            folder = bits[1].strip() if len(bits) > 1 else None
            target = github.clone(bits[0], folder)
            say("Ready: {0}".format(target))
            return 0
        if sub == "pull":
            output = github.pull(rest or None)
            say(output or "Pull ho gaya.")
            return 0
        if sub == "diff":
            return github_show_diff(rest or None)
        if sub == "fix":
            repo, task = _parse_fix(rest)
            if not repo or not task:
                say('Aise likho: wave github fix "owner/repo :: kya karna hai"')
                return 2
            return github.fix_flow(repo, task, None)
    except github.GithubError as exc:
        report_error(exc)
        return 1

    say("")
    say("GitHub commands, UD sir:")
    say("  github login                  token save karo (hidden)")
    say("  github status                 kaun connected hai")
    say("  github logout                 token hatao")
    say("  github list                   aapke repos")
    say("  github clone <owner/repo> [folder]")
    say("  github pull [folder]")
    say("  github diff [folder]          kya badla, file by file")
    say('  github fix "owner/repo :: kya karna hai"')
    say("")
    return 0


def github_login():
    say("")
    say("GitHub token chahiye, UD sir.")
    say("Classic aur fine-grained dono chalenge.")
    say("Private repo ke liye scope: repo. Public read ke liye token ki zaroorat nahi.")
    try:
        token = auth._ask("Token: ").strip()
    except (EOFError, KeyboardInterrupt):
        say("")
        say("Cancel, UD sir. Token save nahi hua.")
        return 1
    info = github.connect(token)
    say("")
    say("Connected: {0}".format(info["login"]))
    if info.get("name"):
        say("Name: {0}".format(info["name"]))
    say("Token: {0} (masked)".format(github._mask(token)))
    say("Type: {0}".format(
        "fine-grained" if info["fine_grained"] else "classic"))
    say("Scopes: {0}".format(
        info["scopes"] or "(fine-grained: scopes header nahi)"))
    if info.get("expires"):
        say("Expires: {0}".format(info["expires"]))
    say("")
    return 0


def github_status():
    info = github.status()
    say("")
    if not info.get("connected"):
        say("GitHub connected nahi hai, UD sir.")
        say("Fix: python -m wave github login")
        say("")
        return 0
    say("Connected: {0}".format(info.get("login") or "(check fail)"))
    if info.get("name"):
        say("Name: {0}".format(info["name"]))
    say("Token: {0} (masked)".format(info["masked"]))
    say("Scopes: {0}".format(info.get("scopes") or "(fine-grained ya none)"))
    if info.get("error"):
        say("Note: {0}".format(info["error"]))
    say("")
    return 0


def github_logout():
    github.remove_token()
    say("GitHub token hata diya, UD sir.")
    return 0


def github_list_repos():
    repos = github.list_repos(30)
    say("")
    if not repos:
        say("Koi repo nahi mila, UD sir.")
        say("")
        return 0
    for item in repos:
        say("  {0:<40} {1:<8} {2}".format(
            item["full_name"],
            "private" if item["private"] else "public",
            item["updated"],
        ))
    say("")
    return 0


def github_show_diff(folder):
    data = github.diff(folder)
    say("")
    say("Repo: {0}".format(data["folder"]))
    say("Branch: {0}".format(data["branch"]))
    if not data["files"]:
        say("Koi change nahi hai, UD sir.")
        say("")
        return 0
    say("Files:")
    for item in data["files"]:
        say("  - {0}".format(item))
    say("")
    say(data["stat"] or "(stat nahi)")
    say("")
    return 0


def cmd_site(argument, _data):
    text = (argument or "").strip()
    if not text or text.lower() in ("list", "sites", "status", "help"):
        say("")
        say(web_control.format_sites())
        say("")
        return 0
    parts = text.split(None, 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    try:
        if sub == "add":
            try:
                words = shlex.split(rest)
            except ValueError:
                words = rest.split()
            if len(words) < 2:
                say("Use: site add <name> <login-url>")
                return 2
            name = " ".join(words[:-1])
            url = words[-1]
            site = web_control.add_site(name, url)
            say("OK: site add ho gayi: {0} ({1})".format(
                site["name"], web_control._safe_url(site["login_url"])))
            say("Sign in: web login {0}".format(site["id"]))
            return 0
        if sub in ("remove", "delete"):
            if not rest:
                say("Use: site remove <name>")
                return 2
            site = web_control.remove_site(rest)
            say("OK: custom site hati: {0}".format(site["name"]))
            return 0
        say("Sirf `site`, `site add <name> <url>` ya `site remove <name>` chalta hai.")
        return 2
    except web_control.WebControlError as exc:
        say("Error: {0}".format(exc))
        if getattr(exc, "fix", None):
            say("Fix: {0}".format(exc.fix))
        return 1


def cmd_websession(argument, _data):
    text = (argument or "").strip()
    if not text or text.lower() in ("list", "show", "status", "help"):
        say("")
        say(web_control.format_sessions())
        say("")
        return 0
    parts = text.split(None, 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("forget", "delete", "remove"):
        if not rest:
            say("Use: session forget <site>")
            return 2
        try:
            result = web_control.forget_session(rest)
        except web_control.WebControlError as exc:
            say("Error: {0}".format(exc))
            return 1
        if result["removed"]:
            say("OK: session forget ho gaya: {0}. Saved session file hati.".format(
                result["site"]))
        else:
            say("Koi saved session nahi tha: {0}".format(result["site"]))
        return 0
    say("Sirf `session`, `session list` ya `session forget <site>` chalta hai.")
    return 2


def cmd_voice(argument, data):
    """Free/local voice: listen, wake word, TTS, setup and mic list."""
    text = (argument or "").strip()
    parts = text.split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""

    if not sub or sub in ("status", "help", "--help", "-h"):
        say("")
        say(voice.settings_summary())
        say("")
        say("Voice commands, UD sir:")
        say("  voice listen [seconds]     mic se bolo; text same engine me jayega")
        say("  voice wake on | off        'Hey WAVE' wake word (default OFF)")
        say("  voice tts on | off         WAVE ka jawab bole (default OFF)")
        say("  voice on | off             master voice setting")
        say("  voice greet on | off       startup 'Hello UD sir'")
        say("  voice lang hi-IN | en-IN   language setting")
        say("  voice mic <index>          microphone device index")
        say("  voice mics                 microphone list")
        say("  voice say <text>           TTS se bolo (TTS ON par)")
        say("  voice setup [--install]    kya missing hai; install se pehle size + yes")
        say("  audio kabhi save/upload nahi hota; sab free aur local.")
        say("")
        return 0

    if sub == "on":
        voice.update_setting("enabled", True)
        say("Voice ON, UD sir. Greeting aur listening available hai.")
        result = voice.greet()
        say(("Hello UD sir bolo diya." if result.get("spoken")
             else "Awaaz abhi nahi aayi: {0}".format(result.get("reason"))))
        if voice.load_settings().get("wake_enabled"):
            try:
                voice.start_wake_listener(data)
            except Exception:
                pass
        return 0
    if sub == "off":
        voice.update_setting("enabled", False)
        voice.stop_wake_listener()
        say("Voice OFF, UD sir. WAVE abhi chup rahega aur mic nahi sunega.")
        return 0
    if sub in ("wake", "wake-word", "wakeword"):
        choice = rest.lower().strip()
        if choice in ("on", "off"):
            _ok, message = voice.set_wake(choice == "on", data)
            say(message)
            if choice == "on" and voice.load_settings().get("wake_enabled"):
                status = voice.wake_listener_status()
                if status.get("running"):
                    say("Wake listener chal raha hai. `voice wake off` se band karo.")
            return 0
        st = voice.load_settings()
        say("Wake word 'Hey WAVE': {0} (default OFF)".format(
            "ON" if st.get("wake_enabled") else "OFF"))
        status = voice.wake_listener_status()
        say("Listener: {0}".format("running" if status.get("running")
                                   else "not running"))
        return 0
    if sub == "tts":
        choice = rest.lower().strip()
        if choice in ("on", "off"):
            voice.update_setting("tts_enabled", choice == "on")
            say("Reply TTS (bolkar jawab): {0}".format(
                "ON" if choice == "on" else "OFF"))
            if choice == "on":
                _check = voice.speak("TTS on hai, UD sir.")
                if not _check.get("spoken"):
                    say("TTS abhi bol nahi paya: {0}".format(
                        _check.get("reason")))
                else:
                    say("TTS ready hai, UD sir.")
            return 0
        st = voice.load_settings()
        say("Reply TTS: {0} (default OFF)".format(
            "ON" if st.get("tts_enabled") else "OFF"))
        return 0
    if sub in ("greet", "greeting"):
        choice = rest.lower().strip()
        if choice in ("on", "off"):
            voice.update_setting("greeting_enabled", choice == "on")
            say("Startup greeting: {0}".format("ON" if choice == "on"
                                                else "OFF"))
            return 0
        st = voice.load_settings()
        say("Startup greeting: {0}".format(
            "ON" if st.get("greeting_enabled") else "OFF"))
        return 0
    if sub in ("lang", "language"):
        choice = rest.strip()
        if choice in ("hi-IN", "en-IN"):
            voice.update_setting("language", choice)
            say("Voice language: {0}".format(choice))
            return 0
        say("Language: {0}. Use: voice lang hi-IN | en-IN".format(
            voice.load_settings().get("language")))
        return 0
    if sub in ("mic", "device"):
        if not rest:
            say("Mic device: {0}. Use: voice mic <index>".format(
                voice.load_settings().get("device")))
            return 0
        try:
            index = int(rest.split()[0])
            if index < 0:
                raise ValueError
        except (ValueError, IndexError):
            say("Mic device index poora number do: voice mic 0")
            return 2
        voice.update_setting("device", index)
        say("Mic device set: {0}".format(index))
        return 0
    if sub in ("mics", "mic-list", "devices"):
        rows, message = voice.list_mics()
        say("")
        say(voice.format_mics(rows, message))
        say("")
        return 0
    if sub == "say":
        if not rest:
            say("Use: voice say <text>")
            return 2
        result = voice.speak(rest)
        if result.get("spoken"):
            say("OK: bola - {0}".format(result.get("text")))
        else:
            say("Awaaz nahi aayi: {0}".format(result.get("reason")))
        return 0
    if sub == "setup":
        if rest.lower().strip() == "--install":
            say(voice.install_setup())
        else:
            say("")
            say(voice.format_setup())
            say("")
        return 0
    if sub in ("listen", "patao"):
        timeout = 6.0
        if rest:
            try:
                timeout = max(1.0, float(rest.split()[0]))
            except ValueError:
                timeout = 6.0
        st = voice.load_settings()
        if not st.get("enabled"):
            say("Voice OFF hai, UD sir. Pehle `voice on` chalao.")
            return 1
        # One microphone: pause wake listener while this command listens.
        was_wake = bool(voice.wake_listener_status().get("running"))
        if was_wake:
            voice.stop_wake_listener()
        say("Sun raha hoon... ({0} seconds)".format(int(timeout)))
        transcript, error = voice.listen_once(timeout=timeout)
        if was_wake and voice.load_settings().get("wake_enabled"):
            try:
                voice.start_wake_listener(data)
            except Exception:
                pass
        if error:
            say("Mic sun nahi paya: {0}".format(error))
            say("Fix: voice setup")
            return 1
        if not transcript:
            say("Kuch sunai nahi diya, UD sir. Phir `voice listen` chalao.")
            return 0
        say("Suna: {0}".format(transcript))
        handled = voice.handle_voice_command(transcript, data)
        if handled.get("output"):
            say(handled["output"])
        return 0
    say("Aisa voice command nahi hai: {0}. `voice` se list dekho.".format(
        sub))
    return 2


def cmd_web(argument, data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""

    if sub == "search":
        # `web search <registered-site> <query>` = site search (Gmail/YouTube).
        words = rest.split(None, 1)
        if len(words) == 2 and web_control.get_site(words[0]) is not None:
            say("")
            say(web_control.search_site(words[0], words[1]))
            say("")
            return 0
        count = web.DEFAULT_RESULTS
        match = re.search(r"(?:^|\s)(?:--count|-n)\s+(\d+)(?=\s|$)", rest)
        if match:
            count = int(match.group(1))
            rest = (rest[:match.start()] + " " + rest[match.end():]).strip()
        if not rest:
            say('Words do: python -m wave web search "python asyncio"')
            return 2
        try:
            found = web.search(rest, count)
        except web.WebError as exc:
            report_error(exc)
            return 1
        say("")
        say(web.format_results(found))
        say("")
        return 0

    if sub == "open":
        if not rest:
            say("URL do: web open https://example.com")
            return 2
        say(web_control.open_url(rest))
        return 0

    if sub == "read":
        if not rest:
            say(web_control.read_page())
            return 0
        try:
            page = web.fetch(rest)
        except web.WebError as exc:
            report_error(exc)
            return 1
        say("")
        say(web.format_page(page))
        say("")
        return 0

    if sub == "click":
        if not rest:
            say("Use: web click <text or selector>")
            return 2
        say(web_control.click_target(rest))
        return 0

    if sub == "type":
        try:
            words = shlex.split(rest)
        except ValueError:
            words = rest.split()
        if len(words) < 2:
            say("Use: web type <field> <text>")
            return 2
        say(web_control.type_field(words[0], " ".join(words[1:])))
        return 0

    if sub == "press":
        if not rest:
            say("Use: web press <key>")
            return 2
        say(web_control.press_key(rest))
        return 0

    if sub in ("send", "post", "tweet"):
        say(web_control.send_action(rest or "Send"))
        return 0

    if sub == "screenshot":
        say(web_control.page_screenshot())
        return 0

    if sub in ("login", "signin"):
        words = rest.split()
        wait = "--wait" in words
        words = [item for item in words if item != "--wait"]
        if not words:
            say("Use: web login <site> [--wait]")
            return 2
        say(web_control.login_open(words[0]))
        if wait:
            say(web_control.check_login(words[0], wait=True))
        return 0

    if sub in ("check", "check-login"):
        if not rest:
            say("Use: web check <site>")
            return 2
        say(web_control.check_login(rest.split()[0]))
        return 0

    say("")
    say("Web commands, UD sir:")
    say('  web search "words"       DuckDuckGo, phir Bing (public search)')
    say("  web read [url]           current Chromium page, ya URL ka text")
    say("  web open <url>           Chromium me kholo, title/text wapas")
    say("  web click <text|selector>  click (approval; send par extra confirm)")
    say("  web type <field> <text>    field me type (approval; password nahi)")
    say("  web press <key>          key dabao (approval)")
    say("  web send [button]        send/post/comment (what + where confirm)")
    say("  web screenshot           data/screenshots/ me page ka photo")
    say("  web search <site> <query>  Gmail/YouTube/GitHub/X/LinkedIn search")
    say("  web login <site> [--wait]  sign-in window kholo (aap khud login karo)")
    say("  web check <site>         login check; ho gaya to session save")
    say("  site [list|add|remove]   site registry")
    say("  session [list|forget <site>]  saved sessions (cookies+storage only)")
    say("")
    return 0


def cmd_clip(argument, data):
    text = (argument or "").strip()
    parts = text.split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    if not sub or sub in ("help", "--help", "-h"):
        say("")
        say("Clipboard commands, UD sir:")
        say("  clip get              clipboard ka text padho (secret refuse)")
        say("  clip set <text>       clipboard me text set karo (length log only)")
        say("  Clipboard ka text logs me nahi jata; sirf length.")
        say("")
        return 0
    if sub in ("get", "read", "paste"):
        try:
            content = clipboard.get_text()
        except clipboard.ClipboardError as exc:
            say("Error: {0}".format(exc))
            if exc.fix:
                say("Fix: {0}".format(exc.fix))
            return 1
        if not content:
            say("Clipboard khali hai, UD sir.")
            actionlog.record("clip", "get", "chars=0")
            return 0
        say("Clipboard ({0} chars):".format(len(content)))
        say(content)
        return 0
    if sub in ("set", "copy", "write"):
        if rest == "":
            say("Use: clip set <text>")
            return 2
        try:
            count = clipboard.set_text(rest)
        except clipboard.ClipboardError as exc:
            say("Error: {0}".format(exc))
            if exc.fix:
                say("Fix: {0}".format(exc.fix))
            return 1
        say("OK: clipboard me {0} character set. Text log me nahi likha.".format(
            count))
        return 0
    say("Aisa clip command nahi hai: {0}. `clip` se help dekho.".format(sub))
    return 2


def cmd_notify(argument, data):
    text = (argument or "").strip()
    low = text.lower()
    if not text or low in ("status", "help", "--help", "-h"):
        say("")
        say(notify.settings_summary())
        say("")
        say("Use: notify <text>  |  notify on  |  notify off")
        say("")
        return 0
    if low == "on":
        notify.set_enabled(True)
        say("Auto notification ON, UD sir (lamba kaam poora hone par).")
        return 0
    if low == "off":
        notify.set_enabled(False)
        say("Auto notification OFF, UD sir.")
        return 0
    if low in ("long on", "long off"):
        notify.update_setting("on_long_task", low.endswith("on"))
        say("Long task notification: {0}".format(
            "ON" if low.endswith("on") else "OFF"))
        return 0
    result = notify.notify(text)
    if result.get("sent"):
        say("OK: notification bhej diya (local).")
        return 0
    say("Notification nahi gaya: {0}".format(result.get("reason") or "unknown"))
    return 1


def cmd_usage(argument, data):
    choice = (argument or "").strip().lower()
    if choice in ("reset", "clear", "wipe"):
        usage.reset()
        say("OK: usage/token tracker reset ho gaya, UD sir.")
        return 0
    if choice in ("today", "aaj"):
        say("")
        say(usage.format_summary(period="today"))
        say("")
        return 0
    if choice in ("", "status", "all", "total"):
        say("")
        say(usage.format_summary(period="all"))
        say("")
        return 0
    say("Use: usage | usage today | usage reset")
    return 2


def _agents_worker(data):
    """Build the worker callable for `agents <task>` from current provider."""
    provider, model = _current_ai(data)
    if not provider:
        raise providers.ProviderError(
            "Provider set nahi hai, UD sir. Pehle key add karo.",
            "python -m wave api add")
    if not model:
        model = providers.defaults(provider)[0]
    if provider == "ollama":
        key = "ollama"
        try:
            v = _vault().open()
            if v.has(provider):
                key = v.key(provider)
        except Exception:
            key = "ollama"
    else:
        v = _vault().open()
        if not v.has(provider):
            raise providers.ProviderError(
                "{0} ki key nahi hai, UD sir.".format(provider),
                "python -m wave api add")
        key = v.key(provider)

    def worker(part, index):
        answer, _history = agent.Agent(provider, model, key).run(
            part, allow_agents=False)
        return _safe_text(answer, key, 4000)

    return worker


def cmd_agents(argument, data):
    text = (argument or "").strip()
    low = text.lower()
    if not text or low in ("help", "--help", "-h"):
        say("")
        say(agents.status_summary())
        say("")
        say("Multi-agent commands, UD sir:")
        say("  agents <task>       bada/multi-part kaam 2-4 parallel helpers me")
        say("  agents status       last helpers ka status")
        say("  Chhota kaam seedha chalta hai; har helper same Risk Warning maangta hai.")
        say("  Ek helper fail ho to baaki ka jawab rehta hai.")
        say("")
        return 0
    if low in ("status", "last"):
        status = agents.last_status()
        say("")
        say(agents.status_summary())
        for item in status.get("helpers") or []:
            say("  [{0}] {1}: {2}".format(
                item.get("index"), item.get("status"),
                (item.get("error") or item.get("task") or "")[:100]))
        say("")
        return 0
    try:
        worker = _agents_worker(data)
    except providers.ProviderError as exc:
        report_error(exc)
        return 1
    say("Agents kaam shuru, UD sir... ({0})".format(agents.mode_for(text)))

    def on_event(event):
        message = event.get("message")
        if message:
            say(str(message))

    result = agents.run_agents(text, worker, on_event=on_event)
    say("")
    say(result.get("answer") or "(khaali jawab aaya)")
    say("")
    return 0


def _mobile_cli_submit(data):
    """CLI fallback submit: phone command runs through cli.handle."""
    import contextlib
    import io

    def submit(text):
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                handle(text, data)
        except Exception as exc:
            mobile.publish_system("Phone command fail: {0}".format(exc))
            return False
        output = buffer.getvalue().strip()
        if output:
            mobile.publish_reply(output)
        return True

    return submit


def cmd_mobile(argument, data):
    text = (argument or "").strip()
    parts = text.split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("", "status", "help", "--help", "-h"):
        say("")
        say(mobile.status_text())
        say("")
        say("Use: mobile on | mobile off | mobile status | mobile port <n>")
        say("GUI me MOBILE LINK tab se link copy karo aur phone browser me kholo.")
        say("")
        return 0
    if sub in ("on", "start"):
        callback = mobile.get_registered_submit() or _mobile_cli_submit(data)
        try:
            info = mobile.start(submit=callback)
        except mobile.MobileError as exc:
            say("Mobile link start nahi hua: {0}".format(exc))
            if exc.fix:
                say("Fix: {0}".format(exc.fix))
            return 1
        say("Mobile link ON, UD sir (sirf local WiFi/LAN).")
        say("Link: {0}".format(info.get("link")))
        say("Status: {0}".format(info.get("status")))
        say("Token har baar naya milta hai. Band karne ke liye: mobile off")
        return 0
    if sub in ("off", "stop"):
        mobile.stop()
        say("Mobile link OFF. Server band ho gaya, UD sir.")
        return 0
    if sub == "port":
        try:
            info = mobile.set_port(rest)
        except mobile.MobileError as exc:
            say("Port set nahi hua: {0}".format(exc))
            if exc.fix:
                say("Fix: {0}".format(exc.fix))
            return 1
        say("Port saved: {0} (data/mobile.json).".format(info.get("port")))
        if info.get("restarted"):
            say("Server naye port par restart hua; naya token bhi naya hai.")
            say("Link: {0}".format(info.get("link")))
        return 0
    say("Aisa mobile command nahi hai: {0}. `mobile` se help dekho.".format(sub))
    return 2


def cmd_trash(argument, data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""

    if sub == "restore":
        item = parts[1].strip() if len(parts) > 1 else ""
        try:
            original = trash.restore(item)
        except trash.TrashError as exc:
            say(str(exc))
            return 1
        actionlog.record("trash_restore", original, "ok")
        say("Wapas aa gaya, UD sir: {0}".format(original))
        return 0

    if sub and sub != "list":
        say("Sirf `trash` ya `trash restore <id>` chalta hai.")
        return 2

    entries = trash.entries()
    if not entries:
        say("Trash khali hai, UD sir.")
        return 0
    say("")
    say("{0:<24} {1:<20} {2}".format("id", "deleted", "original"))
    for entry in entries:
        say("{0:<24} {1:<20} {2}".format(
            entry["id"], entry["deleted"], entry["original"]))
    say("")
    say("Wapas laane ke liye: python -m wave trash restore <id>")
    say("")
    return 0


def cmd_log(argument, data):
    count = 20
    text = (argument or "").strip()
    if text.isdigit():
        count = max(1, min(int(text), 200))
    lines = actionlog.tail(count)
    if not lines:
        say("Abhi koi action nahi hua, UD sir.")
        return 0
    say("")
    for line in lines:
        say("  " + line)
    say("")
    return 0


def cmd_keys(argument, data):
    sub = (argument or "").strip().lower()
    if sub not in ("", "check"):
        say("Sirf `keys check` chalta hai, UD sir.")
        return 2
    findings = keys_check.scan()
    if not findings:
        say("Clean, UD sir. Data folder me koi plain API key nahi mili.")
        return 0
    say("Problem mili, UD sir. In files me key jaisa text hai:")
    for path, number, label in findings:
        try:
            shown = path.relative_to(config.BASE_DIR)
        except ValueError:
            shown = path
        say("  {0} line {1}: {2}".format(shown, number, label))
    say("Key sirf `python -m wave api add` se save karo. File se hatao.")
    return 1


def cmd_new(argument, _data):
    text = (argument or "").strip()
    if not text:
        say("")
        say("Kya banana hai, UD sir?")
        say("  new website <folder>")
        say("  new game <folder> [--browser|--python]")
        say("  new app <folder> [--windows|--android]")
        say("")
        return 2

    parts = text.split()
    kind = parts[0].lower()
    option = ""
    words = []
    for word in parts[1:]:
        low = word.lower()
        if low in ("--browser", "--python", "--windows", "--android"):
            option = low[2:]
        else:
            words.append(word)
    folder = " ".join(words).strip()
    path = dev.new(kind, folder or None, option or None)
    return 0 if path is not None else 1


def cmd_preview(argument, _data):
    folder = (argument or "").strip() or dev.ask_folder("my-site")
    return dev.preview(folder)


def cmd_run(argument, _data):
    return dev.run((argument or "").strip() or None)


def cmd_build(argument, _data):
    return dev.build((argument or "").strip() or None)


def _parse_from(text):
    match = re.search(r'--from\s+"([^"]+)"', text)
    if match is None:
        match = re.search(r"--from\s+(\S+)", text)
    return match.group(1) if match else None


def cmd_update(argument, _data):
    text = (argument or "").strip()
    if "--status" in text:
        selfupdate.status_lines()
        return 0
    if "--clean" in text:
        selfupdate.clean()
        return 0
    result = selfupdate.update(from_path=_parse_from(text))
    return 0 if result.get("ok") else 1


def cmd_rollback(_argument, _data):
    result = selfupdate.rollback()
    return 0 if result.get("ok") else 1


def cmd_inspect(argument, _data):
    text = (argument or "").strip()
    if not text or text.lower() in ("help", "--help", "-h"):
        say("")
        say("App Inspector, UD sir (REA-based static reader, v1.16.0):")
        say("  Formats: APK/ZIP, PE/.NET EXE/DLL, ELF, Mach-O, IPA, JAR,")
        say("           JS/Electron bundle, website URL, folder")
        say("  inspect <path-or-url>        analyse and save .md + .json report")
        say("  inspect <path> --deep        on-demand jadx/apktool/androguard")
        say("  inspect <path> --fresh       ignore the cache, analyse again")
        say("  inspect tools                show deep tool status")
        say("  inspect --install <tool>     download jadx, apktool or androguard")
        say("  Reports: reports/inspect-<name>-<date>.md and .json")
        say("  Every finding has evidence (file, offset/entry, snippet) and a")
        say("  separate Limitations section. Samples are read-only, never run.")
        say("")
        say("Safety rules:")
        for rule in inspector.SAFETY_RULES:
            say("  - " + rule)
        say("")
        say("Reports save in: {0}".format(inspector.reports_dir()))
        say("Example: inspect \"D:/Apps/demo.apk\" --fresh")
        say("")
        return 0

    low = text.lower()
    if low == "tools":
        status = inspector.tool_status()
        say("")
        say("Deep tools (optional, on demand):")
        for name in inspector.TOOL_INFO:
            say("  {0:<12} {1}".format(
                name, "ready" if status.get(name) else "missing"))
        say("Install: python -m wave inspect --install jadx")
        say("")
        return 0

    if low.startswith("--install"):
        bits = text.split(None, 1)
        name = bits[1].strip().lower() if len(bits) > 1 else ""
        if not name:
            say("Tool ka naam do: inspect --install jadx")
            return 2
        inspector.install_tool(name)
        return 0

    deep = "--deep" in low
    fresh = "--fresh" in low
    target = text.replace("--deep", "").replace("--fresh", "")
    target = target.strip().strip("\"'").strip()
    result = inspector.analyse_target(
        target, deep=deep, fresh=fresh, request=text)
    report = result["report"]
    say("")
    say(inspector.render_report(report, cached=result.get("cached")))
    say("Report saved: {0}".format(result["path"]))
    if not result.get("cached") and result.get("memory_id"):
        say("Memory note saved: #{0}".format(result["memory_id"]))
    if result.get("cached"):
        say("Cache se aaya. Dobara analyse: inspect <target> --fresh")
    say("")
    return 0


def cmd_memory(argument, _data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""

    if sub in ("", "help"):
        say("")
        say("Local memory commands, UD sir (data/memory.db, this PC only):")
        say("  memory stats              count, kinds, size, search engine")
        say("  memory list [n]           latest memories")
        say("  memory search <text>      keyword + vector search")
        say("  memory add <text>         save a note")
        say("  memory add --kind bug <text>")
        say("  memory forget <id>        remove one memory")
        say("  memory export [path]      write a JSON copy")
        say("  memory clear              remove every memory (asks yes)")
        say("  memory embedder [local|onnx|download|status]")
        say("")
        return 0

    if sub == "stats":
        info = memory.stats()
        say("")
        say("Memories: {0}".format(info["count"]))
        if info["kinds"]:
            say("Kinds: " + ", ".join(
                "{0}={1}".format(kind, total)
                for kind, total in sorted(info["kinds"].items())))
        say("File: {0} ({1} bytes)".format(info["db"], info["size"]))
        say("Keyword search: {0}".format(
            "FTS5 BM25" if info["fts"] else "LIKE fallback"))
        say("Vector search: {0}".format(info["vec"]))
        say("Embedder: {0}".format(info["embedder"]))
        say("")
        return 0

    if sub == "list":
        limit = 10
        if rest:
            try:
                limit = int(rest.split()[0])
            except ValueError:
                say("Number do, jaise: memory list 20")
                return 2
        items = memory.list_memories(limit)
        if not items:
            say("Memory khali hai, UD sir. `memory add <text>` se shuru karo.")
            return 0
        say("")
        for item in items:
            text = item["text"]
            if len(text) > 110:
                text = text[:110] + " ..."
            say("#{0:<4} [{1:<10}] {2}  ({3})".format(
                item["id"], item["kind"], text, item["created"]))
        say("")
        return 0

    if sub == "search":
        if not rest:
            say("Text do: memory search flask routing")
            return 2
        results = memory.search(rest, limit=5)
        if not results:
            say("Kuch nahi mila, UD sir.")
            return 0
        say("")
        for item in results:
            text = item["text"]
            if len(text) > 180:
                text = text[:180] + " ..."
            say("#{0} [{1}] {2}".format(item["id"], item["kind"], text))
            say("     score {0} via {1}".format(
                item.get("score"), item.get("via", "")))
        say("")
        return 0

    if sub == "add":
        kind = "note"
        text = rest
        if rest.startswith("--kind "):
            bits = rest.split(None, 2)
            if len(bits) < 3:
                say("Aise likho: memory add --kind bug <text>")
                return 2
            kind = bits[1].lower()
            text = bits[2]
        if not text.strip():
            say("Text do: memory add Flask chuna kyunki halka hai")
            return 2
        memory_id = memory.add(text, kind=kind, source="cli")
        say("Memory #{0} saved ({1}).".format(
            memory_id, kind if kind in memory.KINDS else "note"))
        return 0

    if sub == "forget":
        if not rest:
            say("Id do: memory forget 3")
            return 2
        target = rest.split()[0]
        if memory.forget(target):
            say("Memory #{0} hata di.".format(target))
            return 0
        say("Memory #{0} mili nahi.".format(target))
        return 1

    if sub == "export":
        target, total = memory.export(rest or None)
        say("Exported {0} memories to: {1}".format(total, target))
        return 0

    if sub == "clear":
        total = memory.count()
        if total == 0:
            say("Memory khali hai, UD sir.")
            return 0
        if not pc.confirm([
            "WAVE ki saari local memories delete hongi: {0}".format(total),
            "Ye wapas nahi aayengi. Pehle export chaho to: memory export",
        ]):
            say("Cancel, UD sir. Kuch delete nahi hua.")
            return 0
        removed = memory.clear()
        say("Clear ho gaya: {0} memories hata di.".format(removed))
        return 0

    if sub == "embedder":
        choice = rest.lower().split()[0] if rest else ""
        if choice in ("", "status"):
            name = memory.get_embedder_name()
            embedder = memory.get_embedder()
            say("Embedder setting: {0}".format(name))
            say("Ab chal raha hai: {0} ({1} dims)".format(
                embedder.name, embedder.dim))
            say("ONNX ready: {0}".format(
                "haan" if memory.OnnxEmbedder.available() else "nahi"))
            say("Default local embedder internet ke bina chalta hai.")
            say("ONNX download: python -m wave memory embedder download")
            return 0
        if choice == "download":
            memory.download_model()
            return 0
        if choice in ("local", "onnx"):
            name = memory.set_embedder(choice)
            say("Embedder set: {0}. Purani memories re-index ho gayi.".format(
                name))
            return 0
        say("Sirf local, onnx, download ya status chalta hai.")
        return 2

    say("Aisa memory command nahi hai: {0}. `memory` se list dekho.".format(
        sub))
    return 2


# ------------------------------------------------------------ coding agent
def cmd_act(_argument, _data):
    coder.set_mode("act")
    say("ACT mode ON, UD sir.")
    say("Ab WAVE file edit aur command chala sakta hai.")
    say("Har edit se pehle diff aur `Apply this change? (yes/no)` aayega.")
    say("Wapas Plan mode: plan")
    return 0


def cmd_plan(_argument, _data):
    coder.set_mode("plan")
    say("PLAN mode ON, UD sir. WAVE sirf padhega, sawal poochhega aur plan likhega.")
    say("Koi file change nahi hogi. Act mode: act")
    return 0


def cmd_auto(argument, _data):
    choice = (argument or "").strip().lower()
    if not choice:
        state = "ON" if coder.auto() else "OFF"
        say("")
        say("Auto-approve: {0}".format(state))
        if coder.auto():
            say("Warning: WAVE bina poochhe edit aur command chalayega.")
            say("Destructive commands par phir bhi alag confirm aayega.")
            say("Band karne ke liye: auto off")
        else:
            say("Har edit aur command se pehle WAVE poochhega.")
            say("ON karne ke liye: auto on")
        say("")
        return 0
    if choice == "on":
        coder.set_auto(True)
        say("")
        say("WARNING, UD sir: Auto-approve ON hai.")
        say("Ab WAVE har edit aur command bina poochhe chalayega.")
        say("Destructive commands (delete, format, reset --hard) par")
        say("phir bhi alag confirm aayega.")
        say("Band karne ke liye: auto off")
        say("")
        return 0
    if choice == "off":
        coder.set_auto(False)
        say("Auto-approve OFF, UD sir. Har edit/command se pehle poochhunga.")
        return 0
    say("Sirf `auto on` ya `auto off` chalta hai, UD sir.")
    return 2


def cmd_autostart(argument, _data):
    choice = (argument or "").strip().lower()
    try:
        if not choice or choice == "status":
            status = pc_control.autostart_status()
            say("")
            say("Auto-start: {0}".format(
                "ON" if status["enabled"] else "OFF"))
            say("  Platform: {0}".format(status["platform"]))
            say("  Entry: {0} ({1})".format(
                status["path"],
                "present" if status["entry_exists"] else "absent"))
            say("  Default OFF. Sirf aapke `autostart on` se entry banti hai.")
            say("  On: autostart on   |   Off: autostart off")
            say("")
            return 0
        if choice == "on":
            status = pc_control.set_autostart(True)
            say("OK: auto-start ON. Startup entry likhi: {0}".format(
                status["path"]))
            say("WAVE agle login par khud start hoga. Band: autostart off")
            return 0
        if choice == "off":
            status = pc_control.set_autostart(False)
            say("OK: auto-start OFF. Startup entry hati: {0}".format(
                status["path"]))
            return 0
        say("Sirf `autostart on`, `autostart off` ya `autostart status`, UD sir.")
        return 2
    except pc_control.AutostartError as exc:
        say("Error: {0}".format(exc))
        return 1


def _pc_words(text):
    try:
        return shlex.split(text or "")
    except ValueError:
        return (text or "").split()


def cmd_pc(argument, data):
    text = (argument or "").strip()
    if not text or text.lower() in ("status", "help", "--help", "-h"):
        say("")
        say(pc_control.settings_summary())
        say("")
        say("Commands:")
        say("  pc on | pc off                 PC control setting")
        say("  pc move X Y                    mouse move (approval)")
        say("  pc click [left|right|double]   mouse click (approval)")
        say("  pc scroll N                    mouse wheel (approval)")
        say("  pc type <text> [--window <title>]  keyboard type (approval)")
        say("  pc hotkey ctrl+c               keyboard shortcut (approval)")
        say("  pc key enter                   single key (approval)")
        say("  pc screenshot [path]           save to data/screenshots (safe)")
        say("  pc windows | pc focus <title>  list/focus windows")
        say("  pc look                        screenshot -> vision model")
        say("  pc stop | pc resume            Emergency STOP latch on/off")
        say("  pc stop-hotkey [on|off|Ctrl+Alt+W]   stop hotkey setting")
        say("  pc session [reset]             session approvals")
        say("  pc install pyautogui|xdotool|wmctrl|scrot   (asks first)")
        say("  pc power shutdown|restart      ALWAYS asks again")
        say("  pc autostart on|off|status     same as autostart command")
        say("")
        return 0
    parts = text.split(None, 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub == "on":
        pc_control.set_enabled(True)
        say("PC control ON, UD sir. Har control action se pehle Risk Warning aayega.")
        return 0
    if sub == "off":
        pc_control.set_enabled(False)
        say("PC control OFF, UD sir. Koi control action nahi chalegi.")
        return 0
    if sub in ("stop",):
        if rest.lower() in ("reset", "clear", "off"):
            pc_control.reset_stop()
            say("Emergency STOP clear. PC control phir se ready hai.")
            return 0
        pc_control.trigger_stop("CLI pc stop")
        say("EMERGENCY STOP ON, UD sir. Ab koi control action nahi chalegi.")
        say("Clear karne ke liye: pc resume")
        return 0
    if sub in ("resume", "recover"):
        pc_control.reset_stop()
        say("Emergency STOP clear, UD sir. Control actions phir se ready hain.")
        return 0
    if sub == "move":
        words = _pc_words(rest)
        if len(words) < 2:
            say("Use: pc move X Y")
            return 2
        say(pc_control.mouse_move(words[0], words[1]))
        return 0
    if sub == "click":
        words = _pc_words(rest)
        button = "left"
        double = False
        for word in words:
            low = word.lower()
            if low in ("left", "right", "middle"):
                button = low
            elif low == "double":
                double = True
        say(pc_control.mouse_click(button, double))
        return 0
    if sub == "scroll":
        words = _pc_words(rest)
        if not words:
            say("Use: pc scroll N (positive upar, negative neeche)")
            return 2
        say(pc_control.mouse_scroll(words[0]))
        return 0
    if sub == "type":
        window = None
        body = rest
        marker = " --window "
        if marker in (" " + rest + " "):
            before, after = (" " + rest).split(marker, 1)
            try:
                window_words = shlex.split(after)
            except ValueError:
                window_words = after.split()
            if window_words:
                window = window_words[0]
                tail = after.strip()[len(window):].strip()
                if tail.startswith('"') and tail.endswith('"'):
                    tail = tail[1:-1]
                elif tail.startswith("'") and tail.endswith("'"):
                    tail = tail[1:-1]
                body = before.strip() + ((" " + tail) if before.strip() else tail)
        say(pc_control.type_text(body, window=window))
        return 0
    if sub == "hotkey":
        if not rest:
            say("Use: pc hotkey ctrl+c")
            return 2
        say(pc_control.hotkey(rest))
        return 0
    if sub in ("key", "press"):
        if not rest:
            say("Use: pc key enter")
            return 2
        say(pc_control.press(rest))
        return 0
    if sub in ("screenshot", "shot"):
        say(pc_control.screenshot(rest or None))
        return 0
    if sub in ("look", "vision", "screen", "read-screen"):
        say(pc_control.read_screen(data))
        return 0
    if sub in ("windows", "list-windows"):
        say(pc_control.list_windows())
        return 0
    if sub in ("focus", "focus-window"):
        if not rest:
            say("Use: pc focus <window title or process>")
            return 2
        say(pc_control.focus_window(rest))
        return 0
    if sub == "stop-hotkey":
        choice = rest.strip()
        if not choice or choice.lower() == "status":
            settings = pc_control.load_settings()
            say("Stop hotkey: {0} [{1}]".format(
                settings["stop_hotkey"],
                "ON" if settings["hotkey_enabled"] else "OFF"))
            return 0
        if choice.lower() == "on":
            pc_control.set_hotkey_enabled(True)
            pc_control.start_hotkey_listener()
            say("Stop hotkey ON.")
            return 0
        if choice.lower() == "off":
            pc_control.set_hotkey_enabled(False)
            say("Stop hotkey OFF.")
            return 0
        ok, message = pc_control.set_stop_hotkey(choice)
        if not ok:
            say("Error: " + message)
            return 2
        say("Stop hotkey set: {0}".format(message))
        return 0
    if sub == "session":
        if rest.strip().lower() == "reset":
            risk.reset_session()
            say("Session approvals clear. Delete/format/shutdown har baar poochenge.")
            return 0
        approved = risk.session_categories()
        say("Session approvals: {0}".format(", ".join(approved) or "none"))
        say("Delete, format aur shutdown phir bhi har baar poochenge.")
        return 0
    if sub == "install":
        if not rest:
            say("Use: pc install pyautogui|xdotool|wmctrl|scrot")
            return 2
        say(pc_control.install_helper(rest.split()[0]))
        return 0
    if sub == "power":
        say(pc_control.power_action(rest.split()[0] if rest else ""))
        return 0
    if sub == "autostart":
        return cmd_autostart(rest, data)
    say("Aisa pc command nahi hai: {0}. `pc` se list dekho.".format(sub))
    return 2


def cmd_work(argument, _data):
    folder = (argument or "").strip()
    if not folder:
        say("")
        say("Workspace: {0}".format(coder.workspace()))
        say("Agent mode: {0}".format(coder.mode().upper()))
        say("Auto-approve: {0}".format("ON" if coder.auto() else "OFF"))
        say("Badalne ke liye: work <folder>")
        say("")
        return 0
    target = coder.set_workspace(folder)
    say("Workspace set: {0}".format(target))
    say("WAVE is folder ke andar hi padhega aur likhega.")
    return 0


def cmd_checkpoints(argument, _data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    ws = coder.workspace()
    if sub in ("", "list"):
        records = checkpoints.list_records(ws)
        say("")
        if not records:
            say("Koi checkpoint nahi hai, UD sir. Act mode me edit karne "
                "par snapshot banega.")
            say("")
            return 0
        say("Checkpoints (newest first), workspace: {0}".format(ws))
        for record in records:
            say("  " + checkpoints.describe(record))
        say("")
        say("Restore: checkpoint restore <id>   |   Clear: checkpoint clear")
        say("")
        return 0
    if sub == "restore":
        if not rest:
            say("Checkpoint id do: checkpoint restore cp001")
            return 2
        result = checkpoints.restore(ws, rest.split()[0])
        say("Restore ho gaya, UD sir: {0} ({1} files wapas).".format(
            result["checkpoint"], result["files"]))
        return 0
    if sub == "clear":
        result = checkpoints.clear(ws)
        say("Checkpoints clear ho gaye: {0} hataye.".format(
            result["removed"]))
        return 0
    say("Aise likho: checkpoints | checkpoint restore <id> | checkpoint clear")
    return 2


def cmd_undo(argument, _data):
    text = (argument or "").strip()
    steps = 1
    if text:
        if not text.isdigit():
            say("Number do, UD sir: undo 2")
            return 2
        steps = int(text)
    result = checkpoints.undo(coder.workspace(), steps)
    say("Undo ho gaya, UD sir: {0} step. Ab workspace {1} par wapas "
        "({2} files).".format(result["undone"], result["checkpoint"],
                              result["files"]))
    say("Bache checkpoints: {0}".format(result["remaining"]))
    return 0


def cmd_rules(_argument, _data):
    say("")
    say(rules.report(coder.workspace()))
    say("")
    return 0


def cmd_mcp(argument, _data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("", "list"):
        data = mcp.load_config()
        servers = data.get("servers") or {}
        say("")
        if not servers:
            say("Koi MCP server nahi hai, UD sir. "
                "Add: mcp add <name> <command...>")
            say("")
            return 0
        say("MCP servers (data/mcp.json):")
        for name, entry in sorted(servers.items()):
            say("  {0:<12} {1:<8} {2}".format(
                name, "enabled" if entry.get("enabled", True) else "off",
                " ".join(entry.get("command") or [])))
        say("")
        say("Test: mcp test <name>   |   Remove: mcp remove <name>")
        say("")
        return 0
    if sub == "add":
        bits = rest.split(None, 1)
        if len(bits) < 2:
            say("Aise likho: mcp add <name> <command...>")
            return 2
        name, command = mcp.add_server(bits[0], bits[1])
        say("MCP server add ho gaya: {0} -> {1}".format(
            name, " ".join(command)))
        return 0
    if sub == "remove":
        if not rest:
            say("Naam do: mcp remove <name>")
            return 2
        name = mcp.remove_server(rest.split()[0])
        say("MCP server hata diya: {0}".format(name))
        return 0
    if sub == "test":
        if not rest:
            say("Naam do: mcp test <name>")
            return 2
        name = rest.split()[0]
        tools = mcp.test_server(name)
        say("MCP server OK: {0} ({1} tool(s)).".format(name, len(tools)))
        for tool in tools[:20]:
            say("  - {0}: {1}".format(
                tool.get("name"), str(tool.get("description") or "")[:80]))
        return 0
    say("MCP commands: mcp list | mcp add <name> <command...> | "
        "mcp remove <name> | mcp test <name>")
    return 2


def cmd_research(argument, _data):
    options = research.parse_args(argument)
    report = research.run(
        options["topic"], deep=options["deep"], sources=options["sources"])
    say("Research done, UD sir: {0} source(s). Report: {1}".format(
        len(report.get("sources") or []),
        report.get("report_path") or "(save nahi hua)"))
    return 0


def _geoview_flags(text):
    """Split `words --flag value --json --fresh` for gods-eye commands."""
    tokens = (text or "").split()
    words, flags = [], {}
    takes_value = {"--min": "min", "--period": "period", "--limit": "limit",
                   "--name": "name", "--group": "group", "--lat": "lat",
                   "--lon": "lon", "--radius": "radius"}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in ("--json", "--fresh"):
            flags[token[2:]] = True
            index += 1
            continue
        if token in takes_value:
            if index + 1 >= len(tokens):
                raise gods_eye.GeoError(
                    "{0} ke baad value do.".format(token),
                    fix="gods-eye {0} --help".format(flags.get("cmd", "")))
            flags[takes_value[token]] = tokens[index + 1]
            index += 2
            continue
        words.append(token)
        index += 1
    return words, flags


def cmd_gods_eye(argument, _data):
    text = (argument or "").strip()
    if not text or text.lower() in ("help", "--help", "-h", "layers", "list"):
        say(gods_eye.format_layers())
        return 0
    parts = text.split(None, 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    try:
        if sub == "quakes":
            _words, flags = _geoview_flags(rest)
            result = gods_eye.fetch_quakes(
                period=flags.get("period", "day"),
                min_mag=flags.get("min", 0.0),
                fresh=bool(flags.get("fresh")),
                limit=int(flags.get("limit", 100)))
        elif sub == "weather":
            words, flags = _geoview_flags(rest)
            if not words:
                raise gods_eye.GeoError(
                    "City do, UD sir: gods-eye weather London",
                    fix="gods-eye weather <city>")
            result = gods_eye.fetch_weather(
                " ".join(words), fresh=bool(flags.get("fresh")))
        elif sub in ("sats", "satellites"):
            _words, flags = _geoview_flags(rest)
            result = gods_eye.fetch_satellites(
                name=flags.get("name"), group=flags.get("group", "stations"),
                fresh=bool(flags.get("fresh")),
                limit=int(flags.get("limit", 100)))
        elif sub in ("webcams", "cams"):
            _words, flags = _geoview_flags(rest)
            result = gods_eye.fetch_webcams(
                fresh=bool(flags.get("fresh")),
                limit=int(flags.get("limit", 150)))
        elif sub == "flights":
            _words, flags = _geoview_flags(rest)
            result = gods_eye.fetch_flights(
                lat=flags.get("lat"), lon=flags.get("lon"),
                radius=flags.get("radius", 250), fresh=bool(flags.get("fresh")),
                limit=int(flags.get("limit", 100)))
        elif sub == "ships":
            _words, flags = _geoview_flags(rest)
            result = gods_eye.ships_result()
        elif sub == "show":
            _words, flags = _geoview_flags(rest)
            results = gods_eye.show_all(
                fresh=bool(flags.get("fresh")),
                limit=int(flags.get("limit", 20)))
            if flags.get("json"):
                say(gods_eye.to_json(results))
            else:
                say(gods_eye.format_show(results))
            return 0
        else:
            raise gods_eye.GeoError(
                "Aisa gods-eye command nahi hai: {0}".format(sub),
                fix="gods-eye")
    except gods_eye.GeoError as exc:
        say("Error: {0}".format(exc))
        if getattr(exc, "fix", None):
            say("Fix: {0}".format(exc.fix))
        return 2
    if flags.get("json"):
        say(gods_eye.to_json(result))
    else:
        say(gods_eye.format_result(result))
    return 0


def cmd_osint(argument, _data):
    parts = (argument or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    if not sub or sub in ("help", "--help", "-h"):
        say("")
        say("OSINT public records, UD sir (no login, no paid API):")
        say("  osint whois <domain>     registrar, dates, name servers")
        say("  osint dns <domain>       A, AAAA, MX, NS, TXT, CNAME")
        say("  osint headers <url>      HTTP status and security headers")
        say("  osint cert <domain>      public SSL certificate")
        say("  osint robots <url>       robots.txt rules")
        say("  osint sitemap <url>      public sitemap URLs")
        say("  osint meta <url>         page title and meta tags")
        say("  osint subdomains <domain>  free subdomains (crt.sh, certspotter, DNS, search)")
        say("  osint harvest <domain>     subdomains + public pages + free modules")
        say("  osint self check-username <username>  apna public profile check")
        say("  osint self check-email <email>        apna public account check")
        say("  Options: --limit N --delay N --timeout N --json")
        say("")
        say("Safety: public sources only. No leaked data, private profiles,")
        say("login-only pages or personal contact details. Self-check sirf")
        say("config.SELF list wale apne username/email par chalta hai.")
        say("")
        return 0
    if sub in ("subdomains", "harvest"):
        words, options = osint_addons.parse_options(rest)
        if not words:
            raise osint.OsintError(
                "Domain do, UD sir: osint {0} example.com".format(sub),
                fix="osint {0} example.com".format(sub))
        quiet = (lambda _line: None) if options["json"] else None
        if sub == "subdomains":
            result = osint_addons.run_subdomains(
                words[0], limit=options["limit"], delay=options["delay"],
                timeout=options["timeout"], stream=quiet)
        else:
            result = osint_addons.run_harvest(
                words[0], limit=options["limit"], delay=options["delay"],
                timeout=options["timeout"], stream=quiet)
        if options["json"]:
            say(osint_addons.to_json(result))
        else:
            say("")
            say(osint_addons.format_result(result))
            say("")
        return 0
    if sub == "self":
        bits = rest.split(None, 1)
        action = bits[0].lower() if bits else ""
        tail = bits[1] if len(bits) > 1 else ""
        if not action or action in ("help", "--help", "-h"):
            say("")
            say("OSINT self-check (sirf apna data, doosre ka nahi):")
            say("  osint self check-username <username>  public profile check")
            say("  osint self check-email <email>        public account check")
            say("  Pehle config.SELF list me apna username/email daalo.")
            say("  Har check se pehle poochha jayega: 'ye tumhara apna hai?'")
            say("  Options: --limit N --delay N --timeout N --json")
            say("")
            return 0
        if action not in ("check-username", "check-email"):
            say("Self-check: check-username ya check-email likho, UD sir.")
            return 2
        words, options = osint_addons.parse_options(
            tail, limit_default=config.OSINT_SELF_LIMIT,
            limit_max=config.OSINT_SELF_MAX_LIMIT)
        if not words:
            raise osint.OsintError(
                "Username ya email do, UD sir.",
                fix="osint self {0} tumhara_naam".format(action))
        quiet = (lambda _line: None) if options["json"] else None
        if action == "check-username":
            result = osint_addons.run_self_username(
                words[0], confirmed=options["confirm"],
                limit=options["limit"], delay=options["delay"],
                timeout=options["timeout"], stream=quiet)
        else:
            result = osint_addons.run_self_email(
                words[0], confirmed=options["confirm"],
                limit=options["limit"], delay=options["delay"],
                timeout=options["timeout"], stream=quiet)
        if options["json"]:
            say(osint_addons.to_json(result))
        else:
            say("")
            say(osint_addons.format_result(result))
            say("")
        return 0
    if not rest:
        say("Target do, UD sir: osint {0} example.com".format(sub))
        return 2
    target = rest.split()[0]
    if sub == "whois":
        data = osint.whois(target)
        say("")
        say(osint.format_whois(data))
        say("")
        return 0
    if sub == "dns":
        data = osint.dns_lookup(target)
        say("")
        say(osint.format_dns(data))
        say("")
        return 0
    if sub == "headers":
        data = osint.http_headers(target)
        say("")
        say(osint.format_headers(data))
        say("")
        return 0
    if sub == "cert":
        data = osint.certificate(target)
        say("")
        say(osint.format_cert(data))
        say("")
        return 0
    if sub == "robots":
        data = osint.robots(target)
        say("")
        say("robots.txt: {0}".format(data.get("url")))
        say("Found: {0} (status {1})".format(
            "haan" if data.get("found") else "nahi", data.get("status")))
        if data.get("found"):
            say("Disallow rules: {0}".format(len(data.get("disallow") or [])))
            say("Allow rules: {0}".format(len(data.get("allow") or [])))
            if data.get("sitemaps"):
                say("Sitemaps: {0}".format(", ".join(data["sitemaps"][:5])))
            if data.get("crawl_delay") is not None:
                say("Crawl delay: {0}".format(data["crawl_delay"]))
        say("Public source: {0}".format(data.get("link")))
        say("")
        return 0
    if sub == "sitemap":
        data = osint.sitemap(target)
        say("")
        say("sitemap.xml: {0}".format(data.get("url")))
        say("Found: {0} (status {1})".format(
            "haan" if data.get("found") else "nahi", data.get("status")))
        for url in (data.get("urls") or [])[:20]:
            say("  " + url)
        say("Public source: {0}".format(data.get("link")))
        say("")
        return 0
    if sub == "meta":
        data = osint.page_meta(target)
        meta = data.get("meta") or {}
        say("")
        say("Page: {0}".format(data.get("final_url") or data.get("url")))
        say("Title: {0}".format(data.get("title") or "-"))
        for key in ("description", "og_title", "og_description",
                    "og_site_name", "canonical"):
            if meta.get(key):
                say("{0}: {1}".format(key, meta[key]))
        say("Public source: {0}".format(data.get("link")))
        say("")
        return 0
    say("Aisa osint command nahi hai: {0}. `osint` se list dekho.".format(
        sub))
    return 2


COMMANDS = {
    "help": cmd_help,
    "whoami": cmd_whoami,
    "passwd": cmd_passwd,
    "browser": cmd_browser,
    "setup": cmd_setup,
    "api": cmd_api,
    "model": cmd_model,
    "ask": cmd_ask,
    "chat": cmd_chat,
    "keys": cmd_keys,
    "web": cmd_web,
    "voice": cmd_voice,
    "clip": cmd_clip,
    "clipboard": cmd_clip,
    "notify": cmd_notify,
    "usage": cmd_usage,
    "agents": cmd_agents,
    "mobile": cmd_mobile,
    "github": cmd_github,
    "new": cmd_new,
    "preview": cmd_preview,
    "run": cmd_run,
    "build": cmd_build,
    "update": cmd_update,
    "rollback": cmd_rollback,
    "memory": cmd_memory,
    "inspect": cmd_inspect,
    "act": cmd_act,
    "plan": cmd_plan,
    "auto": cmd_auto,
    "work": cmd_work,
    "checkpoints": cmd_checkpoints,
    "checkpoint": cmd_checkpoints,
    "undo": cmd_undo,
    "rules": cmd_rules,
    "mcp": cmd_mcp,
    "research": cmd_research,
    "osint": cmd_osint,
    "gods-eye": cmd_gods_eye,
    "geoview": cmd_gods_eye,
    "pc": cmd_pc,
    "pc-control": cmd_pc,
    "pc_control": cmd_pc,
    "autostart": cmd_autostart,
    "site": cmd_site,
    "sites": cmd_site,
    "session": cmd_websession,
    "sessions": cmd_websession,
    "trash": cmd_trash,
    "log": cmd_log,
    "version": cmd_version,
    "gui": cmd_gui,
    "exit": cmd_exit,
}

ALIASES = {"quit": "exit", "?": "help"}


def run_tool(tool, argument):
    """Run a registry tool. Return an exit code."""
    try:
        output = tool.run(argument)
    except browser.BrowserError as exc:
        report_error(exc)
        return 1
    except Exception as exc:  # A tool must not kill the prompt.
        say("Tool me problem hui, UD sir: {0}".format(exc))
        return 1
    if output:
        say(output)
    return 0


def call_command(handler, argument, data, name=""):
    """Run a command with clean error handling. No traceback, ever."""
    start = time.time()
    label = (name or getattr(handler, "__name__", "command")).strip()
    if label.startswith("cmd_"):
        label = label[4:]
    try:
        result = handler(argument, data)
    except (vault.VaultError, providers.ProviderError,
            selfupdate.SelfUpdateError, dev.DevError,
            memory.MemoryStoreError, inspector.InspectorError,
            coder.CoderError, checkpoints.CheckpointError, mcp.McpError,
            rules.RulesError, research.ResearchError,
            osint.OsintError) as exc:
        report_error(exc)
        result = 1
    except (EOFError, KeyboardInterrupt):
        say("")
        say("Cancel, UD sir.")
        result = 1
    except Exception as exc:  # Last line of defence.
        say("Kuch galat ho gaya, UD sir: {0}".format(exc))
        say("Fix: python -m wave")
        result = 1
    elapsed = time.time() - start
    try:
        if label != "usage":
            usage.record_command(label)
        notify.maybe_task_done(elapsed, label)
    except Exception:
        pass
    return result


def handle(line, data):
    """Run one input line. Return "exit" to close."""
    line = (line or "").strip()
    if not line:
        return ""

    parts = line.split(None, 1)
    name = parts[0].lower()
    argument = parts[1] if len(parts) > 1 else ""
    name = ALIASES.get(name, name)

    handler = COMMANDS.get(name)
    if handler is not None:
        return call_command(handler, argument, data, name=name)

    tool = get_tool(name)
    if tool is not None:
        run_tool(tool, argument)
        return ""

    unknown(name)
    return ""


def unknown(_name):
    say(
        "Yeh command nahi hai, UD sir. `help` dekho, "
        "wapas list mil jayegi."
    )


def _bye(data):
    title = data.get("user", {}).get("call_me") or config.USER_TITLE
    say("")
    say("Bye, {0}. {1} WAVE is closing.".format(title, mark()))


def _save_session(commands, last):
    if commands <= 0:
        return
    try:
        memory.record_session(commands, last)
    except Exception:
        pass


def loop(data):
    """Read commands until exit, Ctrl+C or end of input."""
    commands = 0
    last = ""
    while True:
        try:
            line = input("wave> ")
        except (EOFError, KeyboardInterrupt):
            _save_session(commands, last)
            _bye(data)
            return 0

        stripped = line.strip()
        first = stripped.split(None, 1)[0].lower() if stripped else ""
        if stripped and first not in ("exit", "quit", "bye"):
            commands += 1
            last = stripped

        try:
            result = handle(line, data)
        except KeyboardInterrupt:
            say("")
            say("Stopped. Back at the prompt, UD sir.")
            continue

        if result == "exit":
            _save_session(commands, last)
            _bye(data)
            return 0


def run_argv(data, argv):
    """One command from the command line, after the password gate."""
    name = argv[0].strip().lower()
    argument = " ".join(argv[1:]).strip()

    if name in ("-h", "--help", "help"):
        cmd_help("", data)
        return 0
    if name == "exit":
        return 0
    if name in ("whoami", "version", "passwd"):
        return call_command(COMMANDS[name], "", data) or 0
    if name in ("browser", "setup", "api", "model", "ask", "chat", "keys",
                "web", "github", "new", "preview", "run", "build",
                "update", "rollback", "memory", "inspect", "act", "plan",
                "auto", "work", "checkpoints", "checkpoint", "undo", "rules",
                "mcp", "research", "osint", "trash", "log", "pc",
                "pc-control", "pc_control", "autostart", "gods-eye",
                "geoview", "site", "sites", "session", "sessions",
                "voice", "clip", "clipboard", "notify", "usage", "agents",
                "mobile"):
        return call_command(COMMANDS[name], argument, data)

    tool = get_tool(name)
    if tool is not None:
        return run_tool(tool, argument)

    unknown(name)
    return 2


def main(argv=None):
    prepare_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0].strip().lower() == "gui":
        from . import gui
        return gui.start(argv[1:])
    browser.register_tools()
    banner()

    try:
        data, password = auth.unlock()
    except auth.LockedOut as exc:
        auth._lock_message(exc.seconds)
        return 1
    except (KeyboardInterrupt, EOFError):
        say("")
        say("Cancelled. WAVE did not open.")
        return 1
    except store.StoreError as exc:
        say("")
        say(str(exc))
        return 1
    except auth.AuthError as exc:
        say("")
        say("WAVE cannot open: {0}".format(exc))
        return 1

    session.set_password(password)
    coder.reset()
    mcp.refresh()
    risk.reset_session()
    try:
        pc_control.start_hotkey_listener()
    except Exception:
        pass
    say("")
    greeting(data)
    try:
        voice.greet()
    except Exception:
        pass
    try:
        if voice.load_settings().get("wake_enabled"):
            voice.start_wake_listener(data)
    except Exception:
        pass
    try:
        if argv:
            return run_argv(data, argv)
        return loop(data)
    finally:
        try:
            voice.stop_wake_listener()
        except Exception:
            pass
        pc_control.stop_hotkey_listener()
        try:
            mobile.stop(save=False)
        except Exception:
            pass
        dev.stop_all()
        browser.close_session()
        mcp.close_all()
        session.clear()

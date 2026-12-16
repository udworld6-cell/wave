"""Fixed settings for WAVE.

Everything lives in this one folder, so the folder can go on a USB pendrive
and work on any PC.
"""

from pathlib import Path

APP_NAME = "WAVE"
APP_VERSION = "1.23.0 (Phase 22)"

# The folder that holds wave/, wave.cmd and wave.sh.
BASE_DIR = Path(__file__).resolve().parent.parent

# Data lives next to the code. One JSON file. Safe to copy.
DATA_DIR = BASE_DIR / "data"
DATA_FILE = DATA_DIR / "wave_data.json"
VAULT_FILE = DATA_DIR / "vault.json"

# The two facts WAVE remembers. Nothing else is stored about the user.
# Personal values are not kept in the repo. Your own PC data file can hold
# them; the defaults only use the title, so a fresh clone has no private data.
USER_TITLE = "UD sir"
USER_NAME = "UD"
USER_DOB = ""

# Password rules.
MIN_PASSWORD_LEN = 4
MAX_ATTEMPTS = 3
LOCKOUT_SECONDS = 60

# Hash settings. scrypt is used when Python has it, else pbkdf2.
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
PBKDF2_ROUNDS = 200_000
SALT_BYTES = 16

# Browser engine (Phase 2).
BROWSER_DIR = DATA_DIR / "browser"
BROWSER_ENGINES = ("auto", "chromium")
DEFAULT_ENGINE = "chromium"
# Phase 9: chromium is the default. Old data files saved "auto" as the
# default, so they move to chromium once (revision 2). After that, "auto"
# is a real choice and stays.
BROWSER_SETTINGS_REV = 2
BROWSER_TIMEOUT_MS = 45_000

# AI providers (Phase 3).
API_TIMEOUT = 60
MAX_CHAT_TURNS = 12

# PC tools (Phase 4).
TRASH_DIR = DATA_DIR / "trash"
LOG_FILE = DATA_DIR / "actions.log"
SCREENSHOT_DIR = DATA_DIR / "screenshots"
MAX_TOOL_STEPS = 12

# PC control (Phase 17). Settings live in data/pc_control.json.
PC_CONTROL_FILE = DATA_DIR / "pc_control.json"
PC_STOP_HOTKEY = "Ctrl+Alt+W"
PC_DEFAULT_ENABLED = True

# Web tools (Phase 5).
WEB_CACHE_DIR = DATA_DIR / "cache" / "web"
WEB_CACHE_TTL = 900

# App Inspector (Phase 12).
REPORTS_DIR = BASE_DIR / "reports"
INSPECT_CACHE_DIR = DATA_DIR / "cache" / "inspect"
EXTRA_TOOLS_DIR = BASE_DIR / "tools"

# God's Eye View (Phase 16). Free public feeds, local cache only.
GODS_EYE_CACHE_DIR = DATA_DIR / "cache" / "gods_eye"

# Web sign-in sessions (Phase 18). Cookies + localStorage only, no password.
SESSIONS_DIR = DATA_DIR / "sessions"
WEB_SITES_FILE = DATA_DIR / "web_sites.json"

# Voice (Phase 19). Free/local only; settings in data/voice.json.
VOICE_FILE = DATA_DIR / "voice.json"

# Small extras (Phase 21): notifications and local usage/token tracker.
NOTIFY_FILE = DATA_DIR / "notify.json"
USAGE_FILE = DATA_DIR / "usage.json"

# Mobile link (Phase 22): local LAN live view + phone commands.
MOBILE_FILE = DATA_DIR / "mobile.json"

# Coding agent (Phase 13, part A).
CODER_FIX_TRIES = 3
CODER_COMMAND_TIMEOUT = 120

# Coding agent, part B (Phase 13).
CHECKPOINT_DIR_NAME = ".wave-checkpoints"
RULES_LIMIT = 4000
GLOBAL_RULES_FILE = BASE_DIR / "WAVE_RULES.md"
COMPACT_TOKEN_LIMIT = 3000
COMPACT_KEEP_MESSAGES = 6
MCP_TIMEOUT = 10

# Default models per provider. Used by `model`, api add and the GUI list.
PROVIDER_DEFAULT_MODELS = {
    "openai": ("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"),
    "gemini": ("gemini-2.0-flash", "gemini-2.5-flash"),
    "anthropic": ("claude-3-5-haiku-latest", "claude-3-5-sonnet-latest"),
    "groq": ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
    "openrouter": ("openai/gpt-4o-mini",
                   "meta-llama/llama-3.3-70b-instruct"),
    "ollama": ("llama3.2", "qwen2.5-coder"),
}
# Local Ollama / OpenAI-compatible endpoint. Override with WAVE_OLLAMA_URL.
OLLAMA_BASE_URL = "http://localhost:11434/v1/chat/completions"

# Deep Research + OSINT (Phase 14).
RESEARCH_DEFAULT_SOURCES = 5
RESEARCH_DEEP_SOURCES = 8
RESEARCH_MAX_SOURCES = 15
RESEARCH_HOST_DELAY = 0.8
RESEARCH_MAX_PER_HOST = 3
OSINT_TIMEOUT = 8

# Free OSINT add-ons (Phase 15).
# Put only your own usernames/emails here. Self-check refuses anything else.
SELF = []
OSINT_HARVEST_LIMIT = 50
OSINT_HARVEST_MAX_LIMIT = 500
OSINT_DELAY = 0.5
OSINT_SELF_LIMIT = 10
OSINT_SELF_MAX_LIMIT = 100
OSINT_SELF_DELAY = 0.3

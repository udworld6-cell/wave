"""Provider registry for WAVE.

Every provider has one adapter with chat(messages) -> text and test().
"""

from .anthropic import Anthropic
from .base import Provider, ProviderError, http_error
from .gemini import Gemini
from .groq import Groq
from .ollama import Ollama
from .openai import OpenAI
from .openrouter import OpenRouter

PROVIDERS = {
    "openai": OpenAI,
    "gemini": Gemini,
    "anthropic": Anthropic,
    "groq": Groq,
    "openrouter": OpenRouter,
    "ollama": Ollama,
}

# Small help text, also used by `wave api add`.
SIGNUP = {
    "gemini": "https://aistudio.google.com/app/apikey",
    "groq": "https://console.groq.com/keys",
    "openai": "https://platform.openai.com/api-keys",
    "anthropic": "https://console.anthropic.com/settings/keys",
    "openrouter": "https://openrouter.ai/keys",
}


def names():
    return list(PROVIDERS)


def get(name):
    """The adapter class for this provider name."""
    key = (name or "").strip().lower()
    if key not in PROVIDERS:
        raise ProviderError(
            "Ye provider nahi hai: {0}".format(name or "(khali)"),
            "python -m wave api add    (openai, gemini, anthropic, groq, openrouter)",
        )
    return PROVIDERS[key]


def defaults(name):
    from .. import config
    adapter = get(name)
    table = getattr(config, "PROVIDER_DEFAULT_MODELS", {}) or {}
    return tuple(table.get(adapter.name.lower()) or adapter.default_models)


def create(name, api_key, model=None):
    return get(name)(api_key, model)


__all__ = [
    "PROVIDERS",
    "SIGNUP",
    "Provider",
    "ProviderError",
    "create",
    "defaults",
    "get",
    "names",
]

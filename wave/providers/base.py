"""One small adapter interface for every AI provider.

An adapter knows chat(messages) -> text, chat_step(messages, tools) for the
tool loop, and test() for a cheap real call. Keys go only to that provider's
HTTPS endpoint.
"""

import json
import socket
import urllib.error
import urllib.request


class ProviderError(Exception):
    """A clean, user-fixable error. No key, no URL, no traceback."""

    def __init__(self, message, fix=None, status=None):
        super().__init__(message)
        self.fix = fix
        self.status = status


class ToolCall:
    def __init__(self, call_id, name, arguments):
        self.id = call_id or "call-0"
        self.name = name or ""
        self.arguments = arguments if isinstance(arguments, dict) else {}


class ToolTurn:
    """What the model did in one step: say something, or call tools."""

    def __init__(self, kind, text="", calls=None, assistant=None):
        self.kind = kind  # "text" or "tool"
        self.text = text or ""
        self.calls = calls or []
        self.assistant = assistant or {"role": "assistant", "content": self.text}


def http_error(status, provider):
    """Turn an HTTP status into a short Hinglish message."""
    if status == 401:
        return ProviderError(
            "Key galat hai (401). {0} ne mana kar diya.".format(provider),
            "python -m wave api add",
            401,
        )
    if status == 402:
        return ProviderError(
            "Is key me credit nahi hai (402), UD sir.",
            "provider ke dashboard me billing check karo",
            402,
        )
    if status == 403:
        return ProviderError(
            "Provider ne mana kar diya (403). Credit ya permission ka issue.",
            "provider ke dashboard me billing check karo",
            403,
        )
    if status == 404:
        return ProviderError(
            "404: model ka naam ya address galat hai.",
            "python -m wave model <provider> <model>",
            404,
        )
    if status == 429:
        return ProviderError(
            "Rate limit lag gaya (429), UD sir. Thoda ruk kar try karo.",
            "1 minute baad dobara chalao",
            429,
        )
    if 500 <= status < 600:
        return ProviderError(
            "Provider down hai ({0}). Ye WAVE ki galti nahi hai.".format(status),
            "thodi der baad try karo",
            status,
        )
    return ProviderError(
        "Provider ne error diya ({0}).".format(status),
        "python -m wave api test <provider>",
        status,
    )


class Provider:
    """Base class. Subclasses set the URL and parse the reply."""

    name = ""
    title = ""
    default_models = ()
    base_url = ""
    # Tests only. Production adapters keep this False, so HTTPS is required.
    allow_insecure = False
    timeout = 60

    def __init__(self, api_key, model=None):
        self.api_key = api_key
        self.model = (model or self.default_models[0]).strip()

    # -- helpers -----------------------------------------------------
    def _post(self, url, headers, payload):
        if not url.startswith("https://") and not self.allow_insecure:
            raise ProviderError("Sirf HTTPS allowed hai.")
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=body, method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        for name, value in headers.items():
            request.add_header(name, value)

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as reply:
                raw = reply.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise http_error(exc.code, self.title or self.name) from None
        except urllib.error.URLError:
            raise ProviderError(
                "Internet nahi hai, UD sir. {0} tak nahi pahuncha.".format(
                    self.title or self.name
                ),
                "Wi-Fi check karo, phir: python -m wave api test {0}".format(self.name),
            ) from None
        except (socket.timeout, TimeoutError):
            raise ProviderError(
                "{0} ne time out kiya.".format(self.title or self.name),
                "dobara try karo: python -m wave api test {0}".format(self.name),
            ) from None
        except (OSError, ValueError):
            raise ProviderError(
                "{0} se baat nahi ho payi.".format(self.title or self.name),
                "python -m wave api test {0}".format(self.name),
            ) from None

        try:
            data = json.loads(raw)
        except ValueError:
            raise ProviderError(
                "{0} ka jawab samajh nahi aaya.".format(self.title or self.name),
                "python -m wave api test {0}".format(self.name),
            ) from None
        try:
            from .. import usage
            usage.record_provider_response(
                getattr(self, "name", ""), getattr(self, "model", ""), data)
        except Exception:
            pass
        return data

    def _model_check(self):
        model = (self.model or "").strip()
        bad = any(ch in model for ch in " ?#\\\t\n\r") or ".." in model
        if not model or bad:
            raise ProviderError(
                "Model ka naam theek nahi hai.",
                "python -m wave model {0} {1}".format(
                    self.name, self.default_models[0]
                ),
            )
        return model

    # -- the interface -----------------------------------------------
    def chat(self, messages):
        raise NotImplementedError

    def chat_step(self, messages, tools=None):
        """One step of the tool loop. Default: plain text, no tools."""
        return ToolTurn("text", self.chat(messages))

    def chat_image(self, text, image_data_url, system=None):
        """Send text plus one data-URL image (vision)."""
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({
            "role": "user", "content": text,
            "images": [image_data_url],
        })
        return self.chat(messages)

    def test(self):
        answer = self.chat(
            [{"role": "user", "content": "Reply with only the word OK."}]
        )
        return answer or "OK"


def split_data_url(data_url):
    """Return (mime, base64 text) from data:image/...;base64,..."""
    raw = str(data_url or "")
    if not raw.startswith("data:") or ";base64," not in raw:
        raise ProviderError("Image data URL theek nahi hai.")
    head, payload = raw.split(";base64,", 1)
    mime = head[5:].strip() or "image/png"
    return mime, payload

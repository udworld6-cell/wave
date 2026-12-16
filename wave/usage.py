"""Local usage / token / kharch tracker (Phase 21).

Everything stays in data/usage.json. No data leaves this PC. Each CLI command
or task counts as one command; each model API call records tokens and calls.
Cost is shown when a known model rate exists (static estimate), otherwise the
tracker shows tokens + calls and says the rate is unknown.
"""

import datetime
import json
import threading
from pathlib import Path

from . import config

_LOCK = threading.RLock()

# Static approximate USD per 1M tokens: (input, output). No network call.
MODEL_RATES = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4-turbo": (10.00, 30.00),
    "gpt-3.5-turbo": (0.50, 1.50),
    "claude-3-5-haiku": (0.80, 4.00),
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-haiku": (0.25, 1.25),
    "claude-3-sonnet": (3.00, 15.00),
    "gemini-1.5-flash": (0.075, 0.30),
    "gemini-1.5-pro": (1.25, 5.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "llama3": (0.0, 0.0),
    "qwen2.5": (0.0, 0.0),
}
_RATE_KEYS = sorted(MODEL_RATES, key=len, reverse=True)


def _usage_path():
    raw = getattr(config, "USAGE_FILE", None)
    default = Path(getattr(config, "BASE_DIR", ".")) / "data" / "usage.json"
    if raw is not None and Path(raw) != default:
        return Path(raw)
    return Path(getattr(config, "DATA_DIR", default.parent)) / "usage.json"


def _now_day():
    return datetime.date.today().isoformat()


def _empty_bucket():
    return {
        "commands": 0, "calls": 0, "input_tokens": 0,
        "output_tokens": 0, "tokens": 0, "cost_usd": 0.0,
        "priced_calls": 0, "unpriced_calls": 0,
    }


def _empty_data():
    return {"days": {}, "models": {}, "updated": ""}


def load_data():
    data = _empty_data()
    try:
        saved = json.loads(_usage_path().read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            data["days"] = saved.get("days") if isinstance(
                saved.get("days"), dict) else {}
            data["models"] = saved.get("models") if isinstance(
                saved.get("models"), dict) else {}
            data["updated"] = str(saved.get("updated") or "")
    except Exception:
        pass
    for table in ("days", "models"):
        for key, bucket in list(data[table].items()):
            clean = _empty_bucket()
            if isinstance(bucket, dict):
                for field in clean:
                    if field in bucket:
                        try:
                            clean[field] = (float(bucket[field]) if field ==
                                            "cost_usd" else int(bucket[field]))
                        except (TypeError, ValueError):
                            pass
            data[table][key] = clean
    return data


def _save(data):
    path = _usage_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data["updated"] = datetime.datetime.now(
            datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        temp.replace(path)
        return True
    except Exception:
        return False


def _bump(bucket, commands=0, calls=0, input_tokens=0, output_tokens=0,
          tokens=0, cost_usd=0.0, priced=False, unpriced=False):
    bucket["commands"] += int(commands or 0)
    bucket["calls"] += int(calls or 0)
    bucket["input_tokens"] += int(input_tokens or 0)
    bucket["output_tokens"] += int(output_tokens or 0)
    bucket["tokens"] += int(tokens or 0)
    bucket["cost_usd"] += float(cost_usd or 0.0)
    if priced:
        bucket["priced_calls"] += int(calls or 0)
    if unpriced:
        bucket["unpriced_calls"] += int(calls or 0)


def model_rate(provider=None, model=None):
    """Return (input_per_million, output_per_million) or None."""
    provider_name = str(provider or "").strip().lower()
    name = str(model or "").strip().lower()
    if provider_name == "ollama":
        return (0.0, 0.0)
    for key in _RATE_KEYS:
        if key in name:
            return MODEL_RATES[key]
    return None


def record_command(name="", count=1):
    """Record CLI/GUI commands or tasks (no prompt text, only a count)."""
    with _LOCK:
        data = load_data()
        day = _now_day()
        bucket = data["days"].setdefault(day, _empty_bucket())
        _bump(bucket, commands=count)
        _save(data)
        return dict(bucket)


def record_llm(provider="", model="", input_tokens=0, output_tokens=0,
               total_tokens=None, calls=1, cost_usd=None):
    """Record one or more model calls with tokens and optional known cost."""
    try:
        inp = max(0, int(input_tokens or 0))
        out = max(0, int(output_tokens or 0))
        call_count = max(0, int(calls or 1))
        total = int(total_tokens) if total_tokens is not None else inp + out
        if total_tokens is not None and inp == 0 and out == 0:
            inp, out = 0, total
        elif total_tokens is not None and total > inp + out:
            out += total - (inp + out)
        elif total_tokens is not None:
            total = inp + out
    except (TypeError, ValueError):
        inp, out, total, call_count = 0, 0, 0, 1
    rate = model_rate(provider, model)
    if cost_usd is not None:
        priced = True
        cost = max(0.0, float(cost_usd))
    elif rate is not None:
        priced = True
        cost = (inp / 1_000_000.0) * rate[0] + (
            out / 1_000_000.0) * rate[1]
    else:
        priced = False
        cost = 0.0
    with _LOCK:
        data = load_data()
        day = _now_day()
        bucket = data["days"].setdefault(day, _empty_bucket())
        _bump(bucket, calls=call_count, input_tokens=inp,
              output_tokens=out, tokens=total, cost_usd=cost,
              priced=priced, unpriced=not priced)
        model_name = "{0}/{1}".format(
            str(provider or "unknown").strip().lower(),
            str(model or "unknown").strip().lower())
        mbucket = data["models"].setdefault(model_name, _empty_bucket())
        _bump(mbucket, calls=call_count, input_tokens=inp,
              output_tokens=out, tokens=total, cost_usd=cost,
              priced=priced, unpriced=not priced)
        _save(data)
        return dict(bucket)


def record_usage(*args, **kwargs):
    return record_llm(*args, **kwargs)


def record_provider_response(provider, model, response):
    """Read usage fields from an API response and record them locally."""
    data = response if isinstance(response, dict) else {}
    usage_obj = data.get("usage")
    if not isinstance(usage_obj, dict):
        usage_obj = data.get("usageMetadata")
    if not isinstance(usage_obj, dict):
        usage_obj = {}
    inp = (usage_obj.get("prompt_tokens", usage_obj.get(
        "input_tokens", usage_obj.get("promptTokenCount", 0))))
    out = (usage_obj.get("completion_tokens", usage_obj.get(
        "output_tokens", usage_obj.get("candidatesTokenCount", 0))))
    total = usage_obj.get("total_tokens", usage_obj.get(
        "totalTokenCount"))
    return record_llm(provider=provider, model=model, input_tokens=inp,
                      output_tokens=out, total_tokens=total, calls=1)


def today(day=None):
    data = load_data()
    key = day or _now_day()
    bucket = _empty_bucket()
    if key in data.get("days", {}):
        bucket.update(data["days"][key])
    return bucket


def totals():
    data = load_data()
    bucket = _empty_bucket()
    for day_bucket in (data.get("days") or {}).values():
        for field in bucket:
            if field in day_bucket:
                bucket[field] += day_bucket[field]
    return bucket


def summary():
    return {"today": today(), "total": totals(),
            "models": load_data().get("models") or {}}


def reset():
    with _LOCK:
        _save(_empty_data())
    return True


def format_cost(bucket):
    bucket = bucket or {}
    priced = int(bucket.get("priced_calls") or 0)
    unpriced = int(bucket.get("unpriced_calls") or 0)
    cost = float(bucket.get("cost_usd") or 0.0)
    if priced > 0 and unpriced == 0:
        return "kharch ${0:.4f} (estimated)".format(cost)
    if priced > 0 and unpriced > 0:
        return "kharch ${0:.4f} (estimated) + {1} calls rate unknown".format(
            cost, unpriced)
    if unpriced > 0:
        return "kharch: rate unknown (tokens + calls)"
    return "kharch: $0.0000"


def format_bucket(bucket, label=""):
    bucket = bucket or _empty_bucket()
    prefix = (label + ": ") if label else ""
    return (
        "{prefix}commands {commands} | calls {calls} | tokens {tokens} "
        "| in {inp} out {out} | {cost}".format(
            prefix=prefix, commands=int(bucket.get("commands") or 0),
            calls=int(bucket.get("calls") or 0),
            tokens=int(bucket.get("tokens") or 0),
            inp=int(bucket.get("input_tokens") or 0),
            out=int(bucket.get("output_tokens") or 0),
            cost=format_cost(bucket)))


def card_text():
    return "USAGE: " + format_bucket(today(), label="aaj")


def format_summary(period="all", data=None):
    data = data or summary()
    day = _now_day()
    lines = ["Usage (local only, UD sir) - koi data bahar nahi jata:"]
    lines.append("  " + format_bucket(data["today"],
                                       label="Aaj {0}".format(day)))
    if period != "today":
        lines.append("  " + format_bucket(data["total"], label="Total"))
        models = data.get("models") or {}
        if models:
            lines.append("")
            lines.append("Models:")
            for name in sorted(models):
                lines.append("  " + format_bucket(models[name], label=name))
    lines.append("")
    lines.append("Reset: usage reset")
    return "\n".join(lines)


def format_card():
    return card_text()


# Friendly aliases.
add_command = record_command
add_tokens = record_llm
get_today = today
get_total = totals

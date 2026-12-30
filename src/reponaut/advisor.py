"""Optional advisory review. Only bounded comparison metadata leaves the engine."""

import json
import os
import time
import urllib.parse
import urllib.request
from typing import Any

from .security import redact_secrets
from .store import Record, Store, digest, encode

PROVIDERS = {
    "ollama": ("http://127.0.0.1:11434/api/chat", None),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "deepseek": ("https://api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY"),
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "GEMINI_API_KEY",
    ),
    "openai_compatible": ("", "OPENAI_COMPATIBLE_API_KEY"),
}


def _compatible_url(configured: str | None) -> str:
    if not configured:
        raise ValueError("openai_compatible requires openai_base_url in operator settings")
    parsed = urllib.parse.urlsplit(configured)
    if parsed.username or parsed.password or not parsed.hostname:
        raise ValueError("Invalid openai_base_url")
    host = parsed.hostname.lower()
    loopback = host in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
        raise ValueError("openai_base_url must use https (or http on loopback)")
    base = configured.rstrip("/")
    return base if base.endswith("/chat/completions") else base + "/chat/completions"


PROMPT_VERSION = "2"

ROLES = {
    "cause": "Check whether the original expression contradicts the supplied expectations. Identify a witness.",
    "repair": "Independently calculate the corrected outputs and check every case for regressions.",
    "tests": "Assess case diversity and missing edge cases. Mark insufficient evidence unsure.",
}


def panel(result: Record, provider: str, model: str, store: Store) -> Record:
    reviews = {}
    models = {}
    for role in ROLES:
        selected = getattr(getattr(store, "settings", None), role + "_model", None) or model
        models[role] = selected
        reviews[role] = review(result, provider, selected, store, role=role)
    return {
        "provider": provider,
        "model": model,
        "reviews": reviews,
        "models": models,
        "verdict": "agree"
        if all(item["verdict"] == "agree" for item in reviews.values())
        else "unsure",
    }


def review(
    result: Record,
    provider: str,
    model: str,
    store: Store,
    role: str | None = None,
    *,
    fresh: bool = False,
) -> Record:
    if store.settings.local_only and provider != "ollama":
        raise ValueError("Hosted provider disabled by local_only")
    if not model or len(model) > 128:
        raise ValueError("Specify --model for advisory review")
    facts = {key: result[key] for key in ("threshold", "original", "candidate", "cases")}
    prompt = "Evaluate the change against these cases. Return JSON with verdict (agree or unsure) and reason (string). "
    facts["cases"] = [
        {k: c[k] for k in ("input", "expected", "before", "after") if k in c}
        for c in facts["cases"]
    ]
    if role:
        prompt = ROLES[role] + " " + prompt
        if role == "cause":
            facts.pop("candidate")
            facts["cases"] = [
                {k: v for k, v in case.items() if k != "after"} for case in facts["cases"]
            ]
    messages = [{"role": "user", "content": redact_secrets(prompt + encode(facts).decode())}]
    local = provider == "ollama"
    if provider not in PROVIDERS:
        raise ValueError("Unknown advisory provider")
    url, credential = PROVIDERS[provider]
    if provider == "openai_compatible":
        url = _compatible_url(store.settings.openai_base_url)
    body = {"model": model, "messages": messages, "stream": False}
    headers = {"Content-Type": "application/json"}
    if local:
        body.update(format="json", options={"num_predict": store.settings.response_tokens})
    else:
        if not credential:
            raise ValueError("Missing credential name")
        token = os.environ.get(credential)
        if not token:
            raise ValueError(f"Missing {credential}")
        headers["Authorization"] = "Bearer " + token
        body["max_completion_tokens" if provider == "openai" else "max_tokens"] = (
            store.settings.response_tokens
        )
        body["response_format"] = {"type": "json_object"}
    raw = encode(body)
    if len(raw) > 4096:
        raise ValueError("Review budget exceeded")
    key = "review-" + digest(PROMPT_VERSION.encode() + url.encode() + raw)
    cached = store.db.execute("SELECT data FROM cache WHERE key=?", (key,)).fetchone()
    if cached and not fresh:
        saved: Record = json.loads(cached[0])
        return saved
    request = urllib.request.Request(url, raw, headers)
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    for attempt in range(3):
        try:
            store.reserve_request(hosted=not local)
            with client.open(request, timeout=20) as response:
                response_data = response.read(32769)
                if len(response_data) > 32768:
                    raise ValueError("Provider response exceeded byte limit")
                answer = json.loads(response_data)
            break
        except urllib.error.HTTPError as exc:
            if attempt == 2 or exc.code not in {429, 502, 503, 504}:
                raise
            time.sleep(2 ** (attempt + 1))
        except (urllib.error.URLError, TimeoutError):
            fallback = store.settings.local_fallback_model
            if local or not fallback or fresh:
                raise
            alternative = review(result, "ollama", fallback, store, role)
            return dict(alternative, fallback_provider="ollama", fallback_model=fallback)
    try:
        data = json.loads((answer if local else answer["choices"][0])["message"]["content"])
        if (
            not isinstance(data, dict)
            or set(data) != {"verdict", "reason"}
            or data["verdict"] not in ("agree", "unsure")
            or not isinstance(data["reason"], str)
            or len(data["reason"]) > 1024
        ):
            raise ValueError("Invalid advisory response")
        data["reason"] = redact_secrets(data["reason"])
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Malformed provider response") from exc
    usage = answer.get("usage", {})
    counts = (
        (answer.get("prompt_eval_count"), answer.get("eval_count"))
        if local
        else (usage.get("prompt_tokens"), usage.get("completion_tokens"))
        if isinstance(usage, dict)
        else (None, None)
    )
    validated = [v if type(v) is int and 0 <= v <= 10**9 else None for v in counts]
    with store.db:
        store.db.execute(
            "INSERT INTO usage(provider, model, created, input_tokens, output_tokens) VALUES (?,?,?,?,?)",
            (provider, model, int(time.time()), *validated),
        )
        store.db.execute("INSERT OR REPLACE INTO cache VALUES (?,?)", (key, encode(data)))
    return data


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any) -> None:
        return None

"""Minimal LLM client for the AI verdict (no SDK dependency).

Providers
  * anthropic — Messages API (LLM_API_KEY = an Anthropic key)
  * openai    — any OpenAI-compatible /chat/completions endpoint (OpenAI, OpenRouter,
                Groq, DeepSeek, Together...). Set LLM_BASE_URL and the model names.
The key stays server-side and is scrubbed from every error.
"""
from __future__ import annotations

import json
import re

import httpx

from .. import config

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"


class LLMError(Exception):
    pass


def enabled() -> bool:
    return bool(config.LLM_API_KEY and config.LLM_PROVIDER in ("anthropic", "openai")
                and config.LLM_QUICK_MODEL and config.LLM_JUDGE_MODEL)


def grok_enabled() -> bool:
    """Grok (xAI) second-opinion verdicts: key and both model names set."""
    return bool(config.GROK_API_KEY and config.GROK_QUICK_MODEL and config.GROK_JUDGE_MODEL)


def _describe(exc: Exception, timeout: float) -> str:
    """'Type: message'. httpx timeouts carry no message, which left the panel showing a bare
    'ReadTimeout:'; say what happened instead."""
    detail = str(exc).strip()
    if not detail and isinstance(exc, httpx.TimeoutException):
        detail = f"no reply from the AI service within {timeout:.0f}s"
    return f"{type(exc).__name__}: {detail or 'no details'}"


def _scrub(msg: str, key: str | None = None) -> str:
    k = key if key is not None else config.LLM_API_KEY
    return msg.replace(k, "***") if k else msg


class LLMClient:
    """provider / api_key / base_url / extra_body default to the main LLM_* settings;
    pass them to talk to another service (e.g. grok_client())."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 45.0,
                 provider: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, extra_body: dict | None = None) -> None:
        self.transport, self.timeout = transport, timeout
        self.provider = provider or config.LLM_PROVIDER
        self.api_key = config.LLM_API_KEY if api_key is None else api_key
        self.base_url = config.LLM_BASE_URL if base_url is None else base_url
        self.extra_body = config.LLM_EXTRA_BODY if extra_body is None else extra_body
        self.calls = 0
        self.tokens_in = self.tokens_out = 0

    async def complete(self, system: str, user: str, model: str, max_tokens: int = 400) -> str:
        self.calls += 1
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as c:
                if self.provider == "anthropic":
                    r = await c.post(ANTHROPIC_URL, headers={
                        "x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                        "content-type": "application/json"},
                        json={"model": model, "max_tokens": max_tokens, "temperature": 0.2,
                              "system": system, "messages": [{"role": "user", "content": user}]})
                    r.raise_for_status()
                    body = r.json()
                    u = body.get("usage") or {}
                    self.tokens_in += int(u.get("input_tokens") or 0)
                    self.tokens_out += int(u.get("output_tokens") or 0)
                    return strip_reasoning("".join(b.get("text", "") for b in body.get("content") or []
                                                   if b.get("type") == "text"))
                base = (self.base_url or "https://api.openai.com/v1").rstrip("/")
                r = await c.post(f"{base}/chat/completions",
                                 headers={"Authorization": f"Bearer {self.api_key}"},
                                 json={**self.extra_body,
                                       "model": model, "max_tokens": max_tokens, "temperature": 0.2,
                                       "messages": [{"role": "system", "content": system},
                                                    {"role": "user", "content": user}]})
                r.raise_for_status()
                body = r.json()
                u = body.get("usage") or {}
                self.tokens_in += int(u.get("prompt_tokens") or 0)
                self.tokens_out += int(u.get("completion_tokens") or 0)
                # reasoning models on OpenAI-compatible hosts may also send `reasoning_content`
                # separately; only `content` is the answer
                return strip_reasoning(((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        except Exception as exc:
            raise LLMError(_scrub(_describe(exc, self.timeout), self.api_key)[:200]) from None

    async def x_search(self, prompt: str, model: str, from_date: str, max_turns: int = 2,
                       timeout: float = 90.0) -> dict:
        """xAI Responses API with the server-side x_search tool (Grok searches X itself).
        Returns {"text", "citations": [urls], "posts_fetched"}. Raises LLMError."""
        self.calls += 1
        base = (self.base_url or "https://api.x.ai/v1").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as c:
                r = await c.post(f"{base}/responses", headers={"Authorization": f"Bearer {self.api_key}"},
                                 json={"model": model, "input": [{"role": "user", "content": prompt}],
                                       "tools": [{"type": "x_search", "from_date": from_date}],
                                       "max_turns": max_turns})
                r.raise_for_status()
                body = r.json()
        except Exception as exc:
            raise LLMError(_scrub(_describe(exc, timeout), self.api_key)[:200]) from None
        texts, urls = [], []
        for item in body.get("output") or []:
            if item.get("type") != "message":
                continue
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    texts.append(part.get("text") or "")
                    urls += [a.get("url") for a in part.get("annotations") or [] if a.get("url")]
        urls += [u if isinstance(u, str) else (u or {}).get("url") for u in body.get("citations") or []]
        u = body.get("usage") or {}
        self.tokens_in += int(u.get("input_tokens") or 0)
        self.tokens_out += int(u.get("output_tokens") or 0)
        tools = u.get("server_side_tool_usage_details") or {}
        return {"text": strip_reasoning("".join(texts)),
                "citations": list(dict.fromkeys(x for x in urls if x)),
                "posts_fetched": int(tools.get("x_posts_fetched") or 0)}


def grok_client(transport: httpx.AsyncBaseTransport | None = None, timeout: float = 45.0) -> LLMClient:
    """Client for xAI's OpenAI-compatible API (the key stays server-side)."""
    return LLMClient(transport=transport, timeout=timeout, provider="openai", api_key=config.GROK_API_KEY,
                     base_url=config.GROK_BASE_URL, extra_body={})


THINK_RE = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.S | re.I)


def strip_reasoning(text: str) -> str:
    """Drop the visible reasoning that 'thinking' models (DeepSeek-R1, Qwen3, Nemotron
    reasoning...) put before their answer, so only the answer is used."""
    text = THINK_RE.sub("", text or "")
    for tag in ("</think>", "</thinking>", "</reasoning>"):   # opening tag cut off / prefilled
        if tag in text.lower():
            text = text[text.lower().rindex(tag) + len(tag):]
    return text.strip()


def _json_objects(text: str):
    """Every balanced {...} block, in order (string-aware)."""
    depth, start, in_str, esc = 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"' and depth:
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0:
                yield text[start:i + 1]


def extract_json(text: str, want_key: str | None = "rating") -> dict:
    """The answer's JSON object. Tolerates ```json fences, chatter and reasoning text:
    prefers the LAST object that parses and has `want_key`, else the last that parses."""
    text = strip_reasoning(text)
    parsed = []
    for chunk in _json_objects(text):
        try:
            obj = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
    if not parsed:
        raise LLMError("no JSON object in reply")
    keyed = [o for o in parsed if want_key and want_key in o]
    return (keyed or parsed)[-1]

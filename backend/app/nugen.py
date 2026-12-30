"""The only module that talks to Nugen. Every failure becomes an ApiError; nothing retries."""
import hashlib
import time
from pathlib import Path

import httpx

from .blueprint import Blueprint, validate
from .errors import ApiError, strict_json

BASE_URL = "https://api.nugen.in/api/v3"
SYSTEM_PROMPT = (Path(__file__).parents[2] / "nugen" / "system-prompt.txt").read_text(encoding="utf-8").strip()
PROMPT_VERSION = "v1-" + hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:8]


class NugenClient:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None):
        self.api_key = api_key
        self._transport = transport

    def request(self, method: str, path: str, **kwargs) -> dict:
        if not self.api_key:
            raise ApiError(503, "MISSING_CREDENTIALS",
                           "NUGEN_API_KEY is not set. Add it to .env and restart, or use a sample blueprint.")
        try:
            with httpx.Client(transport=self._transport, timeout=httpx.Timeout(60, connect=5)) as client:
                res = client.request(method, BASE_URL + path,
                                     headers={"Authorization": f"Bearer {self.api_key}"}, **kwargs)
        except httpx.TimeoutException:
            raise ApiError(504, "PROVIDER_TIMEOUT", "Nugen did not answer in time. Nothing was launched.") from None
        except (httpx.HTTPError, UnicodeError):  # UnicodeError: a non-ASCII key cannot be a header
            raise ApiError(502, "PROVIDER_UNREACHABLE", "Could not reach Nugen.") from None
        if not res.is_success:
            raise self._http_error(res)
        try:
            data = res.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ApiError(502, "PROVIDER_BAD_RESPONSE", "Nugen returned a body that is not a JSON object.")
        return data

    def _http_error(self, res: httpx.Response) -> ApiError:
        extra = {"provider_status": res.status_code,
                 "provider_detail": res.text.replace(self.api_key, "[redacted]")[:300]}
        if res.status_code == 401:
            return ApiError(502, "INVALID_CREDENTIALS", "Nugen rejected the API key. Check NUGEN_API_KEY.", **extra)
        if res.status_code == 403:
            return ApiError(502, "PROVIDER_FORBIDDEN",
                            "Nugen refused access. Check organization membership, model access and credits.", **extra)
        if res.status_code == 429:
            wait = res.headers.get("retry-after", "")
            hint = f" Retry after {wait}s." if wait.isdigit() else " Wait a minute, then retry."
            return ApiError(429, "RATE_LIMITED", "Nugen rate limit reached." + hint, **extra)
        if res.status_code == 504:
            return ApiError(504, "PROVIDER_TIMEOUT", "Nugen hit its own deadline for this generation.", **extra)
        return ApiError(502, "PROVIDER_ERROR", f"Nugen returned HTTP {res.status_code}.", **extra)

    def paged(self, path: str, key: str, **params) -> list[dict]:
        items: list[dict] = []
        while len(items) < 1000:
            try:
                data = self.request("GET", path, params={**params, "limit": 100, "offset": len(items)})
            except ApiError as e:
                if e.body.get("provider_status") == 404:  # documented reply for an empty page
                    break
                raise
            page = data.get(key)
            if not isinstance(page, list) or not all(
                isinstance(m, dict) and isinstance(m.get("model_id"), str) for m in page
            ):
                raise ApiError(502, "PROVIDER_BAD_RESPONSE", f"Nugen's reply has no usable '{key}' list.")
            items += page
            if len(page) < 100:
                break
        return items

    def base_models(self, **flags) -> list[dict]:
        return self.paged("/models/base", "models", type="text-generation", **flags)

    def aligned_models(self, **filters) -> list[dict]:
        return self.paged("/models/aligned", "domain_aligned_models", **filters)

    def complete(self, model_id: str, description: str, repair: tuple[str, str] | None = None) -> tuple[str, int]:
        """One generation call. Returns the raw text and measured wall time in ms.

        `repair` is (rejected output, problems): the model sees its own answer and what was wrong with it."""
        body = {
            "model": model_id,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": description}, *_repair_turns(repair)],
            "stream": False,
            "temperature": 0,
            "max_tokens": 1500,
        }
        start = time.perf_counter()
        data = self.request("POST", "/inference/chat/completions", json=body)
        latency = round((time.perf_counter() - start) * 1000)
        try:
            choice = data["choices"][0]
            content, finish = choice["message"]["content"], choice.get("finish_reason")
        except (KeyError, IndexError, TypeError, AttributeError):
            content = finish = None
        if finish == "length":
            raise ApiError(502, "TRUNCATED_OUTPUT", "The model ran out of tokens before finishing its JSON.",
                           raw=content if isinstance(content, str) else "", latency_ms=latency)
        if not isinstance(content, str) or not content.strip():
            raise ApiError(502, "PROVIDER_BAD_RESPONSE", "Nugen returned no message content.", latency_ms=latency)
        return content, latency


def _repair_turns(repair: tuple[str, str] | None) -> list[dict]:
    if not repair:
        return []
    raw, problems = repair
    return [{"role": "assistant", "content": raw},
            {"role": "user", "content": f"That output was rejected:\n{problems}\nFix only these problems and return the "
                                        "complete corrected JSON object, nothing else."}]


def problems_in(raw: str) -> str | None:
    """What the validator says about an output, one problem per line. None if it is acceptable."""
    try:
        parse_output(raw)
    except ApiError as e:
        return "\n".join(f"- {i['path']}: {i['message']}" for i in e.body.get("issues", [])) or f"- {e}"
    return None


def strip_fence(content: str) -> str:
    """Remove one enclosing code fence, nothing else."""
    text = content.strip()
    lines = text.splitlines()
    if len(lines) >= 3 and lines[0].strip().lower() in ("```", "```json") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1])
    return text


def parse_output(content: str) -> Blueprint | str:
    """A validated Blueprint, or the clarification text. Raises ApiError carrying the raw output."""
    text = strip_fence(content)
    try:
        data = strict_json(text)
        if not isinstance(data, dict):
            raise ValueError("expected one JSON object")
    except ValueError as e:
        raise ApiError(502, "MALFORMED_OUTPUT", f"The model did not return one valid JSON object ({e}).",
                       raw=text) from None
    if "clarification" in data:
        note = data["clarification"]
        if len(data) != 1 or not isinstance(note, str) or not note.strip():
            raise ApiError(502, "MALFORMED_OUTPUT", "The model returned an invalid clarification.", raw=text)
        return note.strip()
    try:
        return validate(data)
    except ApiError as e:
        e.body["raw"] = text
        raise

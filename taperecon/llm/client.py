"""Thin LLM interface: structured output only, validated, retried, cached, and logged.

* ``LLMClient.complete_json`` returns a JSON object that the caller validates against a
  Pydantic schema. Providers use their native structured-output mechanism (Anthropic: a forced
  tool call; OpenAI: ``response_format=json_schema``) - never regex over free text.
* ``structured_call`` validates against the schema and retries up to ``max_retries`` (2) times,
  feeding the validation error back to the model.
* ``CachedLLM`` stores every response on disk keyed by a hash of (model, prompt id+version,
  messages, schema), so re-runs and CI cost nothing.
* ``FakeLLM`` returns scripted responses for deterministic tests.
* Every call returns ``Usage`` (tokens, latency, prompt hash) for the audit log and cost tracking.

Providers are called over HTTPS with ``httpx`` (no SDK dependency). Keys come from .env.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)
PROMPTS_DIR = Path(__file__).with_name("prompts")


@dataclass
class Usage:
    model: str
    prompt_id: str
    prompt_hash: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0
    cached: bool = False
    attempts: int = 1


@dataclass
class Prompt:
    """A versioned prompt loaded from taperecon/llm/prompts/<id>.v<version>.md.

    The file has a system part and a user template separated by a line '---USER---'.
    """

    id: str
    version: int
    system: str
    user_template: str

    @classmethod
    def load(cls, prompt_id: str, version: int = 1) -> Prompt:
        text = (PROMPTS_DIR / f"{prompt_id}.v{version}.md").read_text(encoding="utf-8")
        system, user = text.split("\n---USER---\n", 1)
        return cls(prompt_id, version, system.strip(), user.strip())

    def render(self, **kw: Any) -> str:
        return self.user_template.format(**kw)

    @property
    def key(self) -> str:
        return f"{self.id}.v{self.version}"


class LLMClient(Protocol):
    model: str

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], prompt_key: str
    ) -> tuple[dict[str, Any], Usage]: ...


class InvalidJSON(ValueError):
    """The model answered, but not with a JSON object (e.g. it was cut off at the token limit)."""

    def __init__(self, message: str, text: str, usage: Usage) -> None:
        super().__init__(message)
        self.text = text
        self.usage = usage


RETRY_STATUSES = frozenset({429, 500, 502, 503, 504, 529})


def _post(
    http: httpx.Client,
    url: str,
    body: dict[str, Any],
    tries: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """POST and return the JSON reply. Waits and retries when the server is busy or the
    connection drops, so one hiccup doesn't end a long run. Other errors are raised at once."""
    for attempt in range(1, tries + 1):
        try:
            r = http.post(url, json=body)
            if r.status_code not in RETRY_STATUSES or attempt == tries:
                r.raise_for_status()
                data: dict[str, Any] = r.json()
                return data
        except httpx.TransportError:
            if attempt == tries:
                raise
        sleep(2.0**attempt)  # 2 s, then 4 s
    raise AssertionError("unreachable")


def _hash(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


class AnthropicClient:
    """Anthropic Messages API with a single forced tool whose input_schema is the output schema."""

    def __init__(
        self, api_key: str, model: str, max_tokens: int = 4096, timeout: float = 120
    ) -> None:
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is not set")
        self.model = model
        self.max_tokens = max_tokens
        self._http = httpx.Client(
            base_url="https://api.anthropic.com",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            timeout=timeout,
        )

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], prompt_key: str
    ) -> tuple[dict[str, Any], Usage]:
        t0 = time.monotonic()
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": 0,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "tools": [
                {"name": "submit", "description": "Submit the answer.", "input_schema": schema}
            ],
            "tool_choice": {"type": "tool", "name": "submit"},
        }
        data = _post(self._http, "/v1/messages", body)
        u = data.get("usage", {})
        usage = Usage(
            self.model,
            prompt_key,
            _hash(system, user),
            u.get("input_tokens", 0),
            u.get("output_tokens", 0),
            time.monotonic() - t0,
        )
        for block in data["content"]:
            if block["type"] == "tool_use":
                return block["input"], usage
        raise InvalidJSON("the answer has no structured output", str(data["content"]), usage)


def grammar_friendly(schema: dict[str, Any]) -> dict[str, Any]:
    """Copy of ``schema`` that simple schema-to-grammar converters accept: every ``$ref`` is
    inlined from ``$defs`` and length limits are dropped (they unroll into huge grammars).
    Nothing is lost: the full Pydantic schema still validates the output afterwards."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {
                k: walk(v)
                for k, v in node.items()
                if k
                not in ("$defs", "maxLength", "minLength", "maxItems", "title", "discriminator")
            }
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    out: dict[str, Any] = walk(schema)
    return out


class OpenAIClient:
    """OpenAI Chat Completions with response_format json_schema.

    Also used for local open-weights models: Ollama and llama.cpp's server expose the same API at
    ``base_url`` and turn the JSON schema into a decoding grammar, so even a small model can only
    emit schema-shaped JSON (constrained decoding). No key is needed locally.
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 120,
        base_url: str = "https://api.openai.com",
        require_key: bool = True,
        schema_mode: str = "json_schema",
    ) -> None:
        if require_key and not api_key:
            raise ValueError("OPENAI_API_KEY is not set")
        self.model = model
        self.schema_mode = schema_mode
        self._http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key or 'local'}"},
            timeout=timeout,
        )

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], prompt_key: str
    ) -> tuple[dict[str, Any], Usage]:
        t0 = time.monotonic()
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": (
                {"type": "json_object", "schema": grammar_friendly(schema)}
                if self.schema_mode == "json_object"
                else {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
            ),
        }
        data = _post(self._http, "/v1/chat/completions", body)
        u = data.get("usage", {})
        usage = Usage(
            self.model,
            prompt_key,
            _hash(system, user),
            u.get("prompt_tokens", 0),
            u.get("completion_tokens", 0),
            time.monotonic() - t0,
        )
        text = data["choices"][0]["message"]["content"] or ""
        try:
            return json.loads(text), usage
        except json.JSONDecodeError as e:
            raise InvalidJSON(f"the answer is not valid JSON: {e}", text, usage) from e


@dataclass
class FakeLLM:
    """Deterministic test double. ``responses`` maps a prompt key (e.g. 'label_report_lines.v1')
    to a list of responses returned in order, or to a callable(system, user) -> dict."""

    responses: dict[str, list[dict[str, Any]] | Callable[[str, str], dict[str, Any]]] = field(
        default_factory=dict
    )
    model: str = "fake"
    calls: list[tuple[str, str, str]] = field(default_factory=list)

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], prompt_key: str
    ) -> tuple[dict[str, Any], Usage]:
        self.calls.append((prompt_key, system, user))
        r = self.responses[prompt_key]
        out = r(system, user) if callable(r) else r.pop(0)
        return out, Usage(
            self.model, prompt_key, _hash(system, user), len(user) // 4, len(json.dumps(out)) // 4
        )


class CachedLLM:
    """Disk cache in front of any client. Cache key covers model, prompt, messages and schema."""

    def __init__(self, inner: LLMClient, cache_dir: Path) -> None:
        self.inner = inner
        self.model = inner.model
        self.cache_dir = cache_dir

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], prompt_key: str
    ) -> tuple[dict[str, Any], Usage]:
        key = _hash(self.model, prompt_key, system, user, schema)
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            d = json.loads(path.read_text(encoding="utf-8"))
            u = Usage(**d["usage"])
            u.cached = True
            return d["output"], u
        out, usage = self.inner.complete_json(system, user, schema, prompt_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"output": out, "usage": usage.__dict__}, indent=1, default=str),
            encoding="utf-8",
        )
        return out, usage


class LLMValidationError(Exception):
    def __init__(self, message: str, last_output: Any, usage: Usage) -> None:
        super().__init__(message)
        self.last_output = last_output
        self.usage = usage


def structured_call[T: BaseModel](
    client: LLMClient,
    prompt: Prompt,
    schema: type[T],
    max_retries: int = 2,
    extra_validator: Callable[[T], None] | None = None,
    **render_kw: Any,
) -> tuple[T, Usage]:
    """Call the model, validate with ``schema`` (and ``extra_validator``), retry with the error.

    ``extra_validator`` raises ``ValueError`` for semantic problems a JSON schema can't express
    (e.g. a quoted span that doesn't exist in the source document).
    """
    user = prompt.render(**render_kw)
    json_schema = schema.model_json_schema()
    total = Usage(client.model, prompt.key, _hash(prompt.system, user), attempts=0)
    last: Any = None
    msg = user
    for _attempt in range(max_retries + 1):
        problem: ValueError | None = None
        out: Any = None
        try:
            out, u = client.complete_json(prompt.system, msg, json_schema, prompt.key)
        except InvalidJSON as e:
            out, u, problem = e.text, e.usage, e
        total.input_tokens += u.input_tokens
        total.output_tokens += u.output_tokens
        total.latency_s += u.latency_s
        total.cached = u.cached
        total.attempts += 1
        last = out
        try:
            if problem is not None:
                raise problem
            obj = schema.model_validate(out)
            if extra_validator:
                extra_validator(obj)
            return obj, total
        except (ValidationError, ValueError) as e:
            msg = f"{user}\n\nYour previous answer was invalid:\n{e}\nReturn a corrected answer."
    raise LLMValidationError(
        f"{prompt.key}: output invalid after {max_retries + 1} attempts", last, total
    )


def make_client(
    provider: str, model: str, cache_dir: Path | None = None, use_cache: bool = True
) -> LLMClient:
    """Build a client from settings. ``provider`` in {'anthropic', 'openai', 'local'}.

    'local' talks to an OpenAI-compatible server on ``LOCAL_LLM_URL`` (Ollama or llama.cpp)."""
    from taperecon.config import Settings

    s = Settings()
    inner: LLMClient
    if provider == "anthropic":
        inner = AnthropicClient(s.anthropic_api_key, model)
    elif provider == "openai":
        inner = OpenAIClient(s.openai_api_key, model)
    elif provider == "local":
        inner = OpenAIClient(
            "",
            model,
            timeout=900,
            base_url=s.local_llm_url,
            require_key=False,
            schema_mode=s.local_llm_schema_mode,
        )
    else:
        raise ValueError(f"unknown provider {provider!r}")
    return CachedLLM(inner, cache_dir or s.data_dir / "llm_cache") if use_cache else inner

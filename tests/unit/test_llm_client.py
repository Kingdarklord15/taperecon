"""LLM client: what happens when the server is busy or the model returns broken JSON."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from taperecon.llm import client as c


class Answer(BaseModel):
    value: int


PROMPT = c.Prompt(id="demo", version=1, system="s", user_template="u")


def _openai(replies: list[httpx.Response | Exception]) -> c.OpenAIClient:
    """A client whose server returns ``replies`` in order (no network)."""

    def handler(_request: httpx.Request) -> httpx.Response:
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = c.OpenAIClient("", "m", base_url="http://test", require_key=False)
    client._http = httpx.Client(base_url="http://test", transport=httpx.MockTransport(handler))
    return client


def _reply(content: str) -> httpx.Response:
    body: dict[str, Any] = {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    return httpx.Response(200, text=json.dumps(body))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(c._post, "__defaults__", (3, lambda _seconds: None))


def test_busy_server_and_dropped_connection_are_retried() -> None:
    client = _openai([httpx.Response(429), httpx.ConnectError("down"), _reply('{"value": 7}')])
    answer, usage = c.structured_call(client, PROMPT, Answer)
    assert answer.value == 7 and usage.attempts == 1


def test_gives_up_after_three_tries_and_never_retries_a_bad_key() -> None:
    with pytest.raises(httpx.HTTPStatusError):
        c.structured_call(_openai([httpx.Response(503)] * 3), PROMPT, Answer)
    replies: list[httpx.Response | Exception] = [httpx.Response(401), _reply('{"value": 7}')]
    with pytest.raises(httpx.HTTPStatusError):
        c.structured_call(_openai(replies), PROMPT, Answer)
    assert len(replies) == 1  # the second reply was never asked for


def test_broken_json_is_sent_back_to_the_model_like_any_invalid_answer() -> None:
    client = _openai([_reply('{"value": 7'), _reply('{"value": 7}')])
    answer, usage = c.structured_call(client, PROMPT, Answer)
    assert answer.value == 7
    assert usage.attempts == 2 and usage.input_tokens == 20  # both calls are counted


def test_json_that_never_parses_ends_in_a_validation_error() -> None:
    with pytest.raises(c.LLMValidationError) as e:
        c.structured_call(_openai([_reply("oops")] * 3), PROMPT, Answer)
    assert e.value.last_output == "oops"

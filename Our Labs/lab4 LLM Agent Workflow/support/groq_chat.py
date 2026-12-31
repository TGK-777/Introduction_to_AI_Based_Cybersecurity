"""Thin wrapper around Groq chat completions plus configuration loading.

Both `GroqChat` (live) and `support.offline.ScriptedChat` (demo) expose the same
method, `complete(messages, tools=None, json_mode=False) -> Reply`, so the agents
never need to know which one they are talking to.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import groq
from dotenv import dotenv_values

PROJECT_DIR = Path(__file__).resolve().parent.parent
PLACEHOLDER = "xxx-xxx"


class ChatError(RuntimeError):
    """The model call failed (network, auth, rate limit, bad response)."""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    reasoning: str = ""

    def as_message(self) -> dict[str, Any]:
        """The assistant turn, in the format the chat API expects back."""
        message: dict[str, Any] = {"role": "assistant", "content": self.text or None}
        if self.tool_calls:
            message["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.args)},
                }
                for call in self.tool_calls
            ]
        return message


class GroqChat:
    def __init__(self, model: str, api_key: str, max_tokens: int = 2048):
        self.model = model
        self.max_tokens = max_tokens
        self._client = groq.Groq(api_key=api_key, timeout=20.0, max_retries=1)

    def complete(self, messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False) -> Reply:
        options: dict[str, Any] = {"model": self.model, "messages": messages, "max_completion_tokens": self.max_tokens}
        if tools:
            options["tools"] = tools
            options["tool_choice"] = "auto"
        if json_mode:
            options["response_format"] = {"type": "json_object"}
        if self.model.startswith("openai/gpt-oss"):
            options["reasoning_effort"] = "low"
        try:
            completion = self._client.chat.completions.create(**options)
        except groq.BadRequestError as exc:
            # Groq rejects a reply that breaks strict JSON mode ("json_validate_failed") with HTTP 400.
            # Retry once without JSON mode; the caller parses the JSON itself and fails closed.
            # gpt-oss also fails tool calls now and then ("tool_use_failed"): retry those once as-is.
            if _error_code(exc) not in ("json_validate_failed", "tool_use_failed"):
                raise ChatError(f"Groq request failed (HTTP 400): {_error_code(exc)}") from exc
            options.pop("response_format", None)
            try:
                completion = self._client.chat.completions.create(**options)
            except groq.APIError as retry_exc:
                raise ChatError(f"Groq request failed after retry: {_error_code(retry_exc)}") from retry_exc
        except groq.APIError as exc:
            status = getattr(exc, "status_code", None)
            raise ChatError(f"Groq request failed{f' (HTTP {status})' if status else ''}: {_error_code(exc)}") from exc

        if not completion.choices:
            raise ChatError("Groq returned no choices.")
        choice = completion.choices[0]
        if choice.finish_reason == "length":
            raise ChatError("The model reply was cut off (token limit reached).")
        message = choice.message
        calls = []
        for raw in message.tool_calls or []:
            try:
                args = json.loads(raw.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(raw.id, raw.function.name, args if isinstance(args, dict) else {}))
        return Reply(
            text=message.content or "",
            tool_calls=calls,
            reasoning=getattr(message, "reasoning", None) or "",
        )


def _error_code(exc: Exception) -> str:
    """A short, non-sensitive description: the API's error code if present, else the class name."""
    body = getattr(exc, "body", None)
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return str(code) if code else type(exc).__name__


def load_config() -> dict[str, str]:
    """Settings from `.env` (optional), overridden by `.env.local`. Git ignores both."""
    merged: dict[str, str] = {}
    for name in (".env", ".env.local"):
        merged.update({k: v for k, v in dotenv_values(PROJECT_DIR / name).items() if v is not None})
    return merged


def require(config: dict[str, str], key: str) -> str:
    value = (config.get(key) or "").strip()
    if not value or value == PLACEHOLDER:
        raise ValueError(f"{key} is not set. Add it to .env.local to use live mode.")
    return value

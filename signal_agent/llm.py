"""LLM clients. The agent only depends on `LLMClient.chat`, so tests run without a model."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import requests

from .config import LLMConfig


class LLMError(RuntimeError):
    pass


@dataclass
class LLMReply:
    text: str
    latency_s: float = 0.0
    prompt_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    def chat(self, system: str, user: str, schema: dict | None = None, seed: int = 0, temperature: float | None = None) -> LLMReply: ...


class OllamaClient:
    """Llama 3 served locally by Ollama, with constrained JSON output."""

    def __init__(self, config: LLMConfig | None = None, transcript: str | Path | None = None):
        self.config = config or LLMConfig()
        self.transcript = Path(transcript) if transcript else None

    def available(self) -> bool:
        try:
            r = requests.get(f"{self.config.host}/api/tags", timeout=5)
            r.raise_for_status()
            return any(m["name"] == self.config.model for m in r.json().get("models", []))
        except (requests.RequestException, ValueError, KeyError):
            return False

    def chat(self, system: str, user: str, schema: dict | None = None, seed: int = 0, temperature: float | None = None) -> LLMReply:
        cfg = self.config
        body: dict = {
            "model": cfg.model,
            "stream": False,
            "keep_alive": "30m",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {
                "temperature": cfg.temperature if temperature is None else temperature,
                "seed": seed,
                "num_predict": cfg.num_predict,
                "num_ctx": cfg.num_ctx,
            },
        }
        if schema is not None:
            body["format"] = schema
        if cfg.think is not None:
            body["think"] = cfg.think
        started = time.time()
        try:
            response = requests.post(f"{cfg.host}/api/chat", json=body, timeout=cfg.timeout_s)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise LLMError(f"Ollama request failed: {exc}") from exc
        if "message" not in data:
            raise LLMError(f"unexpected Ollama response: {str(data)[:200]}")
        reply = LLMReply(
            text=data["message"].get("content", ""),
            latency_s=time.time() - started,
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            output_tokens=int(data.get("eval_count") or 0),
        )
        if self.transcript is not None:
            self.transcript.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "key": prompt_key(system, user, seed), "model": cfg.model, "seed": seed, "system": system, "user": user,
                "reply": reply.text, "latency_s": round(reply.latency_s, 2),
                "prompt_tokens": reply.prompt_tokens, "output_tokens": reply.output_tokens,
            }
            with open(self.transcript, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        return reply


def prompt_key(system: str, user: str, seed: int) -> str:
    return hashlib.sha1(f"{seed}\n{system}\n{user}".encode()).hexdigest()


class ReplayClient:
    """Replays a recorded transcript, so a run can be reproduced exactly without the model."""

    def __init__(self, transcript: str | Path):
        self.replies: dict[str, str] = {}
        with open(transcript, encoding="utf-8") as f:
            for line in f:
                record = json.loads(line)
                self.replies[record["key"]] = record["reply"]

    def chat(self, system: str, user: str, schema: dict | None = None, seed: int = 0, temperature: float | None = None) -> LLMReply:
        key = prompt_key(system, user, seed)
        if key not in self.replies:
            raise LLMError("prompt not found in transcript")
        return LLMReply(text=self.replies[key])


class ScriptedClient:
    """Returns canned replies in order. Used by tests to simulate model behaviour and failures."""

    def __init__(self, replies: list[str | Exception]):
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def chat(self, system: str, user: str, schema: dict | None = None, seed: int = 0, temperature: float | None = None) -> LLMReply:
        self.calls.append((system, user))
        if not self.replies:
            raise LLMError("script exhausted")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMReply(text=reply)

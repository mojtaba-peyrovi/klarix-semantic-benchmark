"""Thin cached wrapper around the TypeSafe SDK (DEV_PLAN_JEV_JUDGE sections 3 and 7.1).

One call = one state + a set of yes/no statements -> one probability per statement (speculative
fan-out). Every call is cached on disk by a hash of (model, state, statements), the same idea as
the Claude judge cache, and the cache keeps the real token usage and latency of the original
call so cost and latency stay measurable on cache hits.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from shared.settings import REPO_ROOT

# Pinned exact model id, never an alias (jev-latest moves). Checked 2026-10-22 at
# https://docs.typesafe.ai/models.md
JEV_MODEL = "jev-1.13.0"
# USD per million INPUT tokens, same for jev-1.13.0 and jev-1.14.0; output tokens are free per
# the same page (the API still reports an output-token count, which is not charged).
JEV_PRICE_PER_M_INPUT_USD = 0.042

DEFAULT_CACHE_DIR = REPO_ROOT / "runs" / "jev_judge" / "jev_cache"


def jev_cost_usd(input_tokens: int) -> float:
    return input_tokens * JEV_PRICE_PER_M_INPUT_USD / 1_000_000


@dataclass(frozen=True)
class JevAnswer:
    probs: dict[str, float]  # statement id -> probability of yes
    input_tokens: int
    output_tokens: int  # reported by the API, not charged
    latency_ms: float  # of the original (uncached) call
    cached: bool  # True if this answer came from the local cache

    @property
    def cost_usd(self) -> float:
        return jev_cost_usd(self.input_tokens)


def cache_key(model: str, state: Any, statements: Mapping[str, str]) -> str:
    payload = json.dumps(
        [model, state, sorted(statements.items())], sort_keys=True, ensure_ascii=False
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class JevClient:
    def __init__(
        self,
        model: str = JEV_MODEL,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        client: Any = None,
        read_cache: bool = True,
    ) -> None:
        self.model = model
        self.cache_dir = cache_dir
        self.read_cache = read_cache
        self._client = client

    def _sdk(self) -> Any:
        if self._client is None:
            from typesafe_sdk import TypeSafeClient

            load_dotenv(REPO_ROOT / ".env")
            self._client = TypeSafeClient()
        return self._client

    def close(self) -> None:
        if self._client is not None and hasattr(self._client, "close"):
            self._client.close()

    def ask(self, state: Any, statements: Mapping[str, str]) -> JevAnswer:
        """Ask every statement about `state` in one request. The statements go only in the
        questions, never into the state (the state is data, not instructions)."""
        key = cache_key(self.model, state, statements)
        path = self.cache_dir / f"{key}.json"
        if self.read_cache and path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return JevAnswer(cached=True, **raw)

        from typesafe_sdk import Noul

        questions = {k: Noul(instructions=v) for k, v in statements.items()}
        t0 = time.perf_counter()
        resp = self._sdk().system_one(state=state, questions=questions, model=self.model)
        latency_ms = (time.perf_counter() - t0) * 1000
        answer = JevAnswer(
            probs={k: float(resp.nouls[k].noul) for k in statements},
            input_tokens=int(resp.usage.input_tokens or 0),
            output_tokens=int(resp.usage.output_tokens or 0),
            latency_ms=latency_ms,
            cached=False,
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        stored = {
            "probs": answer.probs,
            "input_tokens": answer.input_tokens,
            "output_tokens": answer.output_tokens,
            "latency_ms": answer.latency_ms,
        }
        path.write_text(json.dumps(stored), encoding="utf-8")
        return answer

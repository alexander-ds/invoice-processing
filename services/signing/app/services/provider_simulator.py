from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from dataclasses import dataclass


class ProviderUnavailableError(Exception):
    pass


class ProviderRateLimitError(Exception):
    pass


class ProviderTimeoutError(Exception):
    pass


class ProviderCorruptResponseError(Exception):
    pass


@dataclass
class ProviderResult:
    signature: str
    provider_reference: str
    signed_at: str


class SigningProviderSimulator:
    def __init__(
        self,
        *,
        min_latency_ms: int = 300,
        max_latency_ms: int = 800,
        fail_503_rate: float = 0.25,
        corrupt_rate: float = 0.05,
        max_requests_per_second: int = 20,
        rng: random.Random | None = None,
    ) -> None:
        self.min_latency_ms = min_latency_ms
        self.max_latency_ms = max_latency_ms
        self.fail_503_rate = fail_503_rate
        self.corrupt_rate = corrupt_rate
        self.max_requests_per_second = max_requests_per_second
        self._rng = rng or random.Random()
        self._window = deque[float]()
        self._window_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(max_requests_per_second)

    async def sign(self, invoice_id: int, idempotency_key: str) -> ProviderResult:
        async with self._semaphore:
            await self._register_request()
            latency = self._rng.randint(self.min_latency_ms, self.max_latency_ms) / 1000
            await asyncio.sleep(latency)

            roll = self._rng.random()
            if roll < self.corrupt_rate / 2:
                raise ProviderTimeoutError("Provider timeout simulated")
            if roll < self.corrupt_rate:
                raise ProviderCorruptResponseError("Provider returned corrupt JSON")
            if roll < self.corrupt_rate + self.fail_503_rate:
                raise ProviderUnavailableError("Provider unavailable (503)")

            signed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            return ProviderResult(
                signature=f"sig-{invoice_id}-{idempotency_key[:8]}",
                provider_reference=f"prov-{invoice_id}-{int(time.time() * 1000)}",
                signed_at=signed_at,
            )

    async def _register_request(self) -> None:
        now = time.monotonic()
        async with self._window_lock:
            cutoff = now - 1.0
            while self._window and self._window[0] < cutoff:
                self._window.popleft()
            if len(self._window) >= self.max_requests_per_second:
                raise ProviderRateLimitError("Provider rate limit exceeded (429)")
            self._window.append(now)

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

import redis.asyncio as aioredis

LIVE_KEY = "haggle:live"
KILL_CHANNEL = "haggle:kill"
KILL_BUDGET_S = 2.0

Hangup = Callable[[str], Awaitable[None]]
LocalKill = Callable[[], Awaitable[None]]


class LiveRegistry(Protocol):
    async def add(self, call_id: str, call_sid: str) -> None: ...

    async def remove(self, call_id: str) -> None: ...

    async def all(self) -> dict[str, str]: ...

    async def publish_kill(self) -> None: ...


@dataclass
class MemoryLive:
    calls: dict[str, str] = field(default_factory=dict)
    kills: int = 0

    async def add(self, call_id: str, call_sid: str) -> None:
        self.calls[call_id] = call_sid

    async def remove(self, call_id: str) -> None:
        self.calls.pop(call_id, None)

    async def all(self) -> dict[str, str]:
        return dict(self.calls)

    async def publish_kill(self) -> None:
        self.kills += 1


class RedisLive:
    def __init__(self, url: str) -> None:
        self.redis = aioredis.from_url(url, decode_responses=True)

    async def add(self, call_id: str, call_sid: str) -> None:
        await self.redis.hset(LIVE_KEY, call_id, call_sid)

    async def remove(self, call_id: str) -> None:
        await self.redis.hdel(LIVE_KEY, call_id)

    async def all(self) -> dict[str, str]:
        data: dict[str, str] = await self.redis.hgetall(LIVE_KEY)
        return data

    async def publish_kill(self) -> None:
        await self.redis.publish(KILL_CHANNEL, str(time.time()))

    async def listen_for_kill(self, on_kill: LocalKill) -> None:
        pubsub = self.redis.pubsub()
        await pubsub.subscribe(KILL_CHANNEL)
        async for message in pubsub.listen():
            if message.get("type") == "message":
                await on_kill()


@dataclass(frozen=True)
class KillReport:
    targeted: int
    hung_up: int
    failed: tuple[str, ...]
    elapsed_ms: int

    @property
    def within_budget(self) -> bool:
        return self.elapsed_ms <= KILL_BUDGET_S * 1000


async def kill_all(
    registry: LiveRegistry,
    hangup: Hangup,
    local: LocalKill | None = None,
    budget_s: float = KILL_BUDGET_S - 0.3,
) -> KillReport:
    started = time.perf_counter()
    calls = await registry.all()

    async def one(call_id: str, sid: str) -> tuple[str, bool]:
        try:
            await hangup(sid)
            return call_id, True
        except Exception:
            return call_id, False

    tasks = [asyncio.ensure_future(one(cid, sid)) for cid, sid in calls.items()]
    side = [asyncio.ensure_future(registry.publish_kill())]
    if local is not None:
        side.append(asyncio.ensure_future(local()))
    done, pending = await asyncio.wait([*tasks, *side], timeout=budget_s)
    for p in pending:
        p.cancel()
    ok = [t.result() for t in tasks if t in done and not t.cancelled() and t.exception() is None]
    hung = {cid for cid, success in ok if success}
    for cid in hung:
        await registry.remove(cid)
    failed = tuple(cid for cid in calls if cid not in hung)
    return KillReport(
        targeted=len(calls),
        hung_up=len(hung),
        failed=failed,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )

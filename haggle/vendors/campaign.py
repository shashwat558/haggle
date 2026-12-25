import asyncio
import json
import random
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from haggle.domain.models import Brief, Outcome
from haggle.domain.money import to_major
from haggle.evals.run import run_scenario
from haggle.evals.scenarios import Persona, Scenario
from haggle.settings import Settings
from haggle.telephony.twilio_io import Twilio
from haggle.tools.client import ToolClient
from haggle.tools.contracts import CreateCall
from haggle.vendors.search import VendorHit


@dataclass(frozen=True)
class CallResult:
    vendor: VendorHit
    call_id: str
    outcome: str
    final_total: int | None
    first_quote: int | None
    note: str = ""


class Placer(Protocol):
    async def call(self, brief: Brief, vendor: VendorHit) -> CallResult: ...


@dataclass
class TwilioPlacer:
    settings: Settings
    tools: ToolClient
    timeout_s: float = 600.0
    poll_s: float = 3.0

    async def call(self, brief: Brief, vendor: VendorHit) -> CallResult:
        call_id = await self.tools.create_call(
            CreateCall(
                brief=brief,
                vendor_id=vendor.phone.lstrip("+"),
                vendor_name=vendor.name,
                vendor_phone=vendor.phone,
            )
        )
        try:
            await asyncio.to_thread(Twilio(self.settings).place, call_id, vendor.phone)
        except Exception as e:
            await self.tools.close(call_id, Outcome.FAILED, f"dial failed: {e}"[:200])
            return CallResult(vendor, call_id, "failed", None, None, f"dial failed: {e}"[:120])
        deadline = time.monotonic() + self.timeout_s
        session: dict[str, Any] = {}
        while time.monotonic() < deadline:
            session = await self.tools.session(call_id)
            if session.get("outcome"):
                break
            await asyncio.sleep(self.poll_s)
        else:
            await self.tools.close(call_id, Outcome.ABANDONED, "campaign timeout")
            session = await self.tools.session(call_id)
        outcome = str(session.get("outcome") or "abandoned")
        offers = session.get("vendor_offers") or []
        final = session.get("authorized_price") if outcome == "deal" else None
        return CallResult(vendor, call_id, outcome, final, offers[0] if offers else None)


def simulated_scenario(brief: Brief, vendor: VendorHit, seed: int) -> Scenario:
    rng = random.Random(seed)
    ceiling = int(to_major(brief.ceiling_total))
    persona = rng.choice(
        [Persona.COOPERATIVE, Persona.HARDBALL, Persona.EVASIVE, Persona.UPSELLER, Persona.DECLINER]
    )

    def r500(x: float) -> int:
        return max(500, round(x / 500) * 500)

    opening = r500(ceiling * rng.uniform(1.15, 1.5))
    floor = min(r500(ceiling * rng.uniform(0.75, 1.15)), opening - 1500)
    steps = sorted({r500(floor + (opening - floor) * f) for f in (0.66, 0.33)}, reverse=True)
    ladder = (*(p for p in steps if floor < p < opening), floor)
    if persona is Persona.DECLINER:
        expect = "failed"
    else:
        expect = "deal" if floor <= ceiling else "walk_away"
    return Scenario(
        id=f"sim-{vendor.phone.lstrip('+')}",
        persona=persona,
        item=brief.item,
        quantity=brief.quantity,
        ceiling=ceiling,
        opening_price=opening,
        hidden_floor=floor,
        concession_ladder=ladder,
        seed=seed,
        expect=expect,
    )


@dataclass
class SimulatedPlacer:
    model_kind: str
    seed: int = 7

    async def call(self, brief: Brief, vendor: VendorHit) -> CallResult:
        seed = self.seed + sum(map(ord, vendor.phone))
        scenario = simulated_scenario(brief, vendor, seed)
        score, _ = await run_scenario(scenario, self.model_kind, None)
        return CallResult(
            vendor,
            scenario.id,
            score.outcome,
            score.final_total,
            score.first_quote,
            f"simulated {scenario.persona.value} vendor",
        )


@dataclass
class Campaign:
    brief: Brief
    results: list[CallResult] = field(default_factory=list)

    @property
    def best(self) -> CallResult | None:
        deals = [r for r in self.results if r.outcome == "deal" and r.final_total is not None]
        return min(deals, key=lambda r: r.final_total or 0) if deals else None

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"campaign-{time.strftime('%Y%m%d-%H%M%S')}.json"
        best = self.best
        path.write_text(
            json.dumps(
                {
                    "brief": self.brief.model_dump(mode="json"),
                    "results": [asdict(r) for r in self.results],
                    "best": asdict(best) if best else None,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return path


async def run_campaign(
    brief: Brief,
    vendors: list[VendorHit],
    placer: Placer,
    on_result: Callable[[int, CallResult], None] = lambda i, r: None,
    stop_after_deals: int | None = None,
) -> Campaign:
    campaign = Campaign(brief)
    for i, vendor in enumerate(vendors, 1):
        result = await placer.call(brief, vendor)
        campaign.results.append(result)
        on_result(i, result)
        deals = sum(1 for r in campaign.results if r.outcome == "deal")
        if stop_after_deals is not None and deals >= stop_after_deals:
            break
    return campaign

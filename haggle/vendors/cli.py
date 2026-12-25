import argparse
import asyncio
import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from haggle.domain.models import Brief
from haggle.domain.money import format_minor
from haggle.settings import Settings, get_settings
from haggle.vendors.campaign import CallResult, Placer, SimulatedPlacer, TwilioPlacer, run_campaign
from haggle.vendors.search import (
    GooglePlaces,
    OpenStreetMap,
    OvertureMaps,
    VendorHit,
    VendorSource,
    find_vendors,
    geocode,
)

DO_NOT_CALL = Path("var/do-not-call.txt")
CAMPAIGNS = Path("var/campaigns")
CALL_HOURS = (10, 19)


def blocked_numbers(path: Path = DO_NOT_CALL) -> frozenset[str]:
    if not path.exists():
        return frozenset()
    return frozenset(
        line.split()[0] for line in path.read_text().splitlines() if line.strip().startswith("+")
    )


def sources(settings: Settings, http: httpx.AsyncClient) -> list[VendorSource]:
    found: list[VendorSource] = []
    if settings.google_places_api_key:
        found.append(GooglePlaces(settings.google_places_api_key.get_secret_value(), http))
    found.append(OvertureMaps(http))
    found.append(OpenStreetMap(http))
    return found


def within_call_hours(now: dt.datetime, hours: tuple[int, int] = CALL_HOURS) -> bool:
    local = now.astimezone(ZoneInfo("Asia/Kolkata"))
    return local.weekday() < 6 and hours[0] <= local.hour < hours[1]


def describe(i: int, v: VendorHit) -> str:
    km = f"{v.distance_m / 1000:.1f} km"
    rating = f" ★{v.rating:.1f} ({v.reviews})" if v.rating else ""
    return f"{i:2}. {v.name[:40]:40} {v.phone:15} {km:>8}{rating}  [{v.source}]"


def describe_result(i: int, r: CallResult) -> str:
    final = format_minor(r.final_total) if r.final_total is not None else "-"
    first = format_minor(r.first_quote) if r.first_quote is not None else "-"
    return (
        f"{i:2}. {r.vendor.name[:32]:32} {r.outcome:10} first {first:>12}  final {final:>12}  "
        f"{r.note}"
    )


async def search(
    settings: Settings, item: str, near: str, radius_m: int, limit: int
) -> list[VendorHit]:
    async with httpx.AsyncClient(timeout=30) as http:
        place = await geocode(http, near)
        print(f"searching for {item!r} within {radius_m / 1000:.0f} km of {place.label[:70]}")
        print(
            "(searching Overture Maps open data; the first search of an area takes about a minute)"
        )
        hits, problems = await find_vendors(
            sources(settings, http), item, place, radius_m, blocked_numbers(), limit
        )
    for name, problem in problems.items():
        print(f"  {name} search failed: {problem}")
    return hits


async def find_cmd(args: argparse.Namespace) -> int:
    settings = get_settings()
    hits = await search(settings, args.item, args.near, args.radius, args.limit)
    if not hits:
        print("no vendors with a phone number found; try a bigger --radius or another area")
        return 1
    for i, v in enumerate(hits, 1):
        print(describe(i, v))
    out = Path("var/vendors-latest.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps([v.as_dict() for v in hits], indent=2, ensure_ascii=False))
    print(f"\nsaved to {out}")
    return 0


async def live_ready(settings: Settings) -> list[str]:
    from haggle.preflight import FAIL, run_checks

    async with httpx.AsyncClient(timeout=20) as http:
        checks = await run_checks(settings, http)
    needed = {"gemini", "speech", "twilio", "tunnel", "tool server"}
    return [f"{c.name}: {c.detail}" for c in checks if c.name in needed and c.status == FAIL]


async def campaign_cmd(args: argparse.Namespace) -> int:
    settings = get_settings()
    brief = Brief.model_validate_json(Path(args.brief).read_text())
    if args.item:
        brief = brief.model_copy(update={"item": args.item})
    if not args.simulate:
        if not args.any_time and not within_call_hours(dt.datetime.now(dt.UTC)):
            print("outside calling hours (10:00 to 19:00 IST, Monday to Saturday); use --any-time")
            return 1
        problems = await live_ready(settings)
        if problems:
            print("can't place real calls yet:\n  " + "\n  ".join(problems))
            print("run with --simulate to rehearse the whole flow with simulated vendors")
            return 1
    hits = await search(settings, brief.item, args.near, args.radius, args.max)
    if not hits:
        print("no vendors with a phone number found")
        return 1
    print()
    for i, v in enumerate(hits, 1):
        print(describe(i, v))
    mode = "simulate these calls" if args.simulate else "CALL these vendors now"
    print(
        f"\nbuying {brief.quantity} {brief.item}, budget ceiling "
        f"{format_minor(brief.ceiling_total)} (never revealed)"
    )
    if not args.yes:
        answer = await asyncio.to_thread(input, f"{mode}? one at a time [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("cancelled, nothing was called")
            return 1
    print()
    async with httpx.AsyncClient(base_url=settings.tool_server_url, timeout=15) as http:
        placer: Placer
        if args.simulate:
            placer = SimulatedPlacer(args.model or settings.agent_provider)
        else:
            from haggle.tools.client import ToolClient

            tools = ToolClient(http, settings.webhook_secret.get_secret_value())
            placer = TwilioPlacer(settings, tools)
        campaign = await run_campaign(
            brief,
            hits,
            placer,
            on_result=lambda i, r: print(describe_result(i, r), flush=True),
            stop_after_deals=args.stop_after,
        )
    path = campaign.save(CAMPAIGNS)
    best = campaign.best
    print()
    if best and best.final_total is not None:
        print(
            f"best deal: {best.vendor.name}, {best.vendor.phone}, "
            f"{format_minor(best.final_total)} for {brief.quantity}"
        )
    else:
        print("no deal within budget this time")
    print(f"saved {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="haggle-vendors")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="find nearby vendors with phone numbers")
    f.add_argument("--item", required=True)
    f.add_argument(
        "--near", required=True, help='an area or address, e.g. "Koramangala, Bengaluru"'
    )
    f.add_argument("--radius", type=int, default=5000, help="metres")
    f.add_argument("--limit", type=int, default=10)
    c = sub.add_parser("campaign", help="find vendors, then negotiate with each one by phone")
    c.add_argument("--near", required=True)
    c.add_argument("--brief", default="examples/brief.json")
    c.add_argument("--item", default="", help="override the brief's item")
    c.add_argument("--radius", type=int, default=5000)
    c.add_argument("--max", type=int, default=5, help="most vendors to call")
    c.add_argument("--stop-after", type=int, default=None, help="stop after this many deals")
    c.add_argument("--simulate", action="store_true", help="simulated vendors instead of calls")
    c.add_argument("--model", default=None, help="agent model for --simulate")
    c.add_argument("--yes", action="store_true", help="skip the confirmation question")
    c.add_argument("--any-time", action="store_true", help="ignore calling hours")
    args = p.parse_args(argv)
    handler = find_cmd if args.cmd == "find" else campaign_cmd
    return asyncio.run(handler(args))


if __name__ == "__main__":
    sys.exit(main())

import datetime as dt
import json

import httpx
import pytest

from haggle.domain.models import Brief
from haggle.vendors.campaign import CallResult, run_campaign, simulated_scenario
from haggle.vendors.cli import blocked_numbers, within_call_hours
from haggle.vendors.phone import to_e164
from haggle.vendors.search import GooglePlaces, Place, VendorHit, osm_shop_pattern, rank

BRIEF = Brief(customer="Acme", item="office chairs", quantity=10, ceiling_total=50_000_00)
HERE = Place(12.9357, 77.6241, "Koramangala")


def hit(name: str, phone: str, km: float, rating: float | None = None) -> VendorHit:
    return VendorHit(name, phone, "", int(km * 1000), "test", rating)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("+91 99000 12218", "+919900012218"),
        ("099000 12218", "+919900012218"),
        ("9900012218", "+919900012218"),
        ("080 2227 3362", "+918022273362"),
        ("91 9900012218", "+919900012218"),
        ("+91 80 2227 3362; +91 99000 12218", "+918022273362"),
        ("12345", None),
        ("", None),
    ],
)
def test_indian_numbers_become_e164(raw: str, want: str | None) -> None:
    assert to_e164(raw) == want


def test_osm_shop_types_follow_the_item() -> None:
    assert "furniture" in osm_shop_pattern("ergonomic office chairs")
    assert "computer" in osm_shop_pattern("laptops")
    assert osm_shop_pattern("saffron") == ""


def test_rank_dedupes_blocks_and_prefers_near_then_rated() -> None:
    hits = [
        hit("far", "+911", 4.2, 4.9),
        hit("near low", "+912", 0.5, 3.0),
        hit("near high", "+913", 0.7, 4.8),
        hit("dupe", "+913", 0.9),
        hit("blocked", "+914", 0.1),
    ]
    ranked = rank(hits, frozenset({"+914"}))
    assert [h.name for h in ranked] == ["near high", "near low", "far"]


async def test_google_places_keeps_operational_vendors_with_phones_in_radius() -> None:
    places = [
        {
            "id": "a",
            "displayName": {"text": "Chair House"},
            "nationalPhoneNumber": "099000 12218",
            "location": {"latitude": 12.94, "longitude": 77.625},
            "rating": 4.5,
            "userRatingCount": 120,
        },
        {
            "id": "b",
            "displayName": {"text": "No Phone"},
            "location": {"latitude": 12.94, "longitude": 77.62},
        },
        {
            "id": "c",
            "displayName": {"text": "Closed"},
            "nationalPhoneNumber": "9876543210",
            "businessStatus": "CLOSED_PERMANENTLY",
            "location": {"latitude": 12.94, "longitude": 77.62},
        },
        {
            "id": "d",
            "displayName": {"text": "Too Far"},
            "nationalPhoneNumber": "9876543211",
            "location": {"latitude": 13.5, "longitude": 77.62},
        },
    ]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"places": places})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        hits = await GooglePlaces("key", http).search("office chairs", HERE, 5000)
    assert [(h.name, h.phone) for h in hits] == [("Chair House", "+919900012218")]
    assert seen[0].headers["X-Goog-Api-Key"] == "key"
    assert "internationalPhoneNumber" in seen[0].headers["X-Goog-FieldMask"]
    assert json.loads(seen[0].content)["textQuery"] == "office chairs shop"


async def test_campaign_picks_the_cheapest_deal_and_can_stop_early() -> None:
    prices = {"+911": ("deal", 48_000_00), "+912": ("walk_away", None), "+913": ("deal", 45_000_00)}

    class Fake:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def call(self, brief: Brief, vendor: VendorHit) -> CallResult:
            self.calls.append(vendor.phone)
            outcome, total = prices[vendor.phone]
            return CallResult(vendor, vendor.phone, outcome, total, None)

    vendors = [hit("a", "+911", 1), hit("b", "+912", 2), hit("c", "+913", 3)]
    campaign = await run_campaign(BRIEF, vendors, Fake())
    assert campaign.best is not None and campaign.best.vendor.name == "c"
    fake = Fake()
    early = await run_campaign(BRIEF, vendors, fake, stop_after_deals=1)
    assert fake.calls == ["+911"] and early.best is not None


def test_simulated_vendors_are_valid_scenarios() -> None:
    for seed in range(200):
        s = simulated_scenario(BRIEF, hit("x", f"+91{seed}", 1), seed)
        assert s.opening_price > s.hidden_floor


def test_calling_hours_are_india_business_hours() -> None:
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    assert within_call_hours(dt.datetime(2026, 12, 24, 11, 0, tzinfo=ist))
    assert not within_call_hours(dt.datetime(2026, 12, 24, 21, 0, tzinfo=ist))
    assert not within_call_hours(dt.datetime(2026, 12, 27, 11, 0, tzinfo=ist))


def test_do_not_call_list(tmp_path: object) -> None:
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    f = tmp_path / "dnc.txt"
    f.write_text("+919900012218 asked not to be called\n# note\n+918022273362\n")
    assert blocked_numbers(f) == {"+919900012218", "+918022273362"}

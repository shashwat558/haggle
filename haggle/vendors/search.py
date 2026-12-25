import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Protocol

import httpx

from haggle.vendors.phone import to_e164

USER_AGENT = "haggle-vendor-search/0.1"
OSM_TAGS = {
    "chair": "furniture|office_supplies",
    "desk": "furniture|office_supplies",
    "table": "furniture",
    "sofa": "furniture",
    "furniture": "furniture",
    "laptop": "computer|electronics",
    "computer": "computer|electronics",
    "printer": "computer|electronics|office_supplies|stationery",
    "paper": "stationery|office_supplies",
    "stationery": "stationery|office_supplies",
    "phone": "mobile_phone|electronics",
    "ac": "electronics|appliance",
    "fan": "electronics|appliance|hardware",
    "paint": "paint|hardware|doityourself",
    "cement": "hardware|doityourself|trade",
    "tile": "tiles|hardware|doityourself",
}


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    label: str


@dataclass(frozen=True)
class VendorHit:
    name: str
    phone: str
    address: str
    distance_m: int
    source: str
    rating: float | None = None
    reviews: int = 0
    place_id: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class VendorSource(Protocol):
    name: str

    async def search(self, item: str, near: Place, radius_m: int) -> list[VendorHit]: ...


def distance_m(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> int:
    r = 6_371_000
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(2 * r * math.asin(math.sqrt(h)))


async def geocode(http: httpx.AsyncClient, query: str) -> Place:
    r = await http.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1},
        headers={"User-Agent": USER_AGENT},
    )
    r.raise_for_status()
    found = r.json()
    if not found:
        raise LookupError(f"could not find a place called {query!r}")
    return Place(float(found[0]["lat"]), float(found[0]["lon"]), str(found[0]["display_name"]))


@dataclass
class GooglePlaces:
    api_key: str
    http: httpx.AsyncClient
    country_code: str = "91"
    name: str = "google"

    async def search(self, item: str, near: Place, radius_m: int) -> list[VendorHit]:
        r = await self.http.post(
            "https://places.googleapis.com/v1/places:searchText",
            headers={
                "X-Goog-Api-Key": self.api_key,
                "X-Goog-FieldMask": ",".join(
                    f"places.{f}"
                    for f in (
                        "id",
                        "displayName",
                        "formattedAddress",
                        "internationalPhoneNumber",
                        "nationalPhoneNumber",
                        "location",
                        "rating",
                        "userRatingCount",
                        "businessStatus",
                    )
                ),
            },
            json={
                "textQuery": f"{item} shop",
                "pageSize": 20,
                "locationBias": {
                    "circle": {
                        "center": {"latitude": near.lat, "longitude": near.lon},
                        "radius": float(min(radius_m, 50_000)),
                    }
                },
            },
        )
        r.raise_for_status()
        hits: list[VendorHit] = []
        for p in r.json().get("places", []):
            if p.get("businessStatus", "OPERATIONAL") != "OPERATIONAL":
                continue
            raw = p.get("internationalPhoneNumber") or p.get("nationalPhoneNumber") or ""
            phone = to_e164(raw, self.country_code) if raw else None
            loc = p.get("location") or {}
            if not phone or "latitude" not in loc:
                continue
            dist = distance_m(near.lat, near.lon, loc["latitude"], loc["longitude"])
            if dist > radius_m:
                continue
            hits.append(
                VendorHit(
                    name=str((p.get("displayName") or {}).get("text", "")),
                    phone=phone,
                    address=str(p.get("formattedAddress", "")),
                    distance_m=dist,
                    source=self.name,
                    rating=p.get("rating"),
                    reviews=int(p.get("userRatingCount", 0)),
                    place_id=str(p.get("id", "")),
                )
            )
        return hits


def osm_shop_pattern(item: str) -> str:
    words = re.findall(r"[a-z]+", item.lower())
    found = [OSM_TAGS[w.rstrip("s")] for w in words if w.rstrip("s") in OSM_TAGS]
    found += [OSM_TAGS[w] for w in words if w in OSM_TAGS]
    return "|".join(dict.fromkeys("|".join(found).split("|"))) if found else ""


@dataclass
class OpenStreetMap:
    http: httpx.AsyncClient
    country_code: str = "91"
    name: str = "openstreetmap"

    async def search(self, item: str, near: Place, radius_m: int) -> list[VendorHit]:
        shops = osm_shop_pattern(item)
        keyword = re.escape(item.split()[-1].rstrip("s")) if item.split() else ""
        clauses = []
        if shops:
            clauses.append(f'nwr(around:{radius_m},{near.lat},{near.lon})["shop"~"^({shops})$"];')
        if keyword:
            clauses.append(
                f'nwr(around:{radius_m},{near.lat},{near.lon})["shop"]["name"~"{keyword}",i];'
            )
        query = f"[out:json][timeout:40];({''.join(clauses)});out center tags;"
        r = await self.http.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": query},
            headers={"User-Agent": USER_AGENT},
            timeout=60,
        )
        r.raise_for_status()
        hits: list[VendorHit] = []
        for e in r.json().get("elements", []):
            tags = e.get("tags", {})
            raw = next(
                (
                    tags[k]
                    for k in ("phone", "contact:phone", "contact:mobile", "mobile")
                    if k in tags
                ),
                "",
            )
            phone = to_e164(raw, self.country_code) if raw else None
            lat = e.get("lat", (e.get("center") or {}).get("lat"))
            lon = e.get("lon", (e.get("center") or {}).get("lon"))
            if not phone or lat is None or lon is None:
                continue
            address = ", ".join(
                tags[k]
                for k in ("addr:housenumber", "addr:street", "addr:suburb", "addr:city")
                if k in tags
            )
            hits.append(
                VendorHit(
                    name=str(tags.get("name", "unnamed shop")),
                    phone=phone,
                    address=address,
                    distance_m=distance_m(near.lat, near.lon, float(lat), float(lon)),
                    source=self.name,
                    place_id=f"osm:{e.get('type')}/{e.get('id')}",
                )
            )
        return hits


def rank(
    hits: list[VendorHit], blocked: frozenset[str] = frozenset(), limit: int = 10
) -> list[VendorHit]:
    seen: set[str] = set()
    out: list[VendorHit] = []
    for h in sorted(hits, key=lambda h: (h.distance_m // 1000, -(h.rating or 0), h.distance_m)):
        if h.phone in seen or h.phone in blocked:
            continue
        seen.add(h.phone)
        out.append(h)
    return out[:limit]


async def find_vendors(
    sources: list[VendorSource],
    item: str,
    near: Place,
    radius_m: int,
    blocked: frozenset[str] = frozenset(),
    limit: int = 10,
) -> tuple[list[VendorHit], dict[str, str]]:
    hits: list[VendorHit] = []
    problems: dict[str, str] = {}
    for source in sources:
        try:
            hits += await source.search(item, near, radius_m)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            problems[source.name] = f"{type(e).__name__}: {e}"[:200]
    return rank(hits, blocked, limit), problems

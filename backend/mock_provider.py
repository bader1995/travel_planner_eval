"""Offline replacement for the RapidAPI flight and hotel searches.

MOCK_API=auto (default)  use the real API; if it fails (quota spent, bad key, network), use the local JSON files
MOCK_API=on              always use the local JSON files
MOCK_API=off             real API only

The mock results have the same shape as the real ones, so the agents, planner and critic run unchanged.
Prices react to the request (travelers, cabin, nights, rooms, dates). Every mock item carries "mock": true.
"""
import json
import logging
import math
import os
import random
import re
import unicodedata
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import travel_planner_multiagent as tp
from mock_data.generate import make_flights

log = logging.getLogger("mock_provider")
MODE = os.getenv("MOCK_API", "auto").strip().lower()
DATA = Path(__file__).parent / "mock_data"
RATES = {"USD": 1.0, "EUR": 0.92, "GBP": 0.79, "MAD": 10.0}   # dataset is in USD
CABIN = {"economy": 1.0, "premium_economy": 1.7, "business": 3.0, "first": 5.0}


def _load(name, key):
    return json.loads((DATA / name).read_text(encoding="utf-8"))[key]


CITIES = _load("cities.json", "cities")
FLIGHTS = {(r["origin"], r["destination"]): r["flights"] for r in _load("flights.json", "routes")}
HOTELS = _load("hotels.json", "hotels")


def _norm(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", " ", text)


def resolve_city(query):
    text = f" {_norm(query)} "
    for name, city in CITIES.items():
        if any(f" {alias} " in text for alias in city["aliases"]):
            return name
    raise ValueError(f"No airport found for {query} (the offline dataset covers: {', '.join(CITIES)})")


def _jitter(*parts):
    """Deterministic +-8% price variation so different dates give slightly different prices."""
    return 0.92 + (zlib.crc32("|".join(map(str, parts)).encode()) % 17) / 100


def _rate():
    return RATES.get(tp.CURRENCY.upper(), 1.0)


def mock_search_flights(req):
    origin, dest = resolve_city(req["origin"]), resolve_city(req["destination"])
    if origin == dest:
        raise ValueError("Origin and destination are the same city")
    options = FLIGHTS.get((origin, dest)) or make_flights(
        random.Random(zlib.crc32(f"{origin}{dest}".encode())), CITIES[origin], CITIES[dest])
    travelers = req["adults"] + 0.75 * req["children"]
    cabin = CABIN.get(req.get("cabin_class", "economy"), 1.0)
    factor = travelers * cabin * _rate() * _jitter(origin, dest, req["checkin"])
    o_sky, d_sky = CITIES[origin]["iata"], CITIES[dest]["iata"]
    link = (f"https://www.skyscanner.net/transport/flights/{o_sky.lower()}/{d_sky.lower()}/"
            f"{req['checkin'][2:].replace('-', '')}/{req['checkout'][2:].replace('-', '')}/"
            f"?adults={req['adults']}&children={req['children']}")
    flights = []
    for f in options:
        span = timedelta(minutes=f["leg_minutes"])
        out_dep = datetime.fromisoformat(f"{req['checkin']}T{f['out_dep']}:00")
        ret_dep = datetime.fromisoformat(f"{req['checkout']}T{f['ret_dep']}:00")
        flights.append({
            "airline": f["airline"], "price": round(f["price_pp"] * factor, 2),
            "out_departure": out_dep.isoformat(), "out_arrival": (out_dep + span).isoformat(),
            "ret_departure": ret_dep.isoformat(), "ret_arrival": (ret_dep + span).isoformat(),
            "minutes": 2 * f["leg_minutes"], "stops": f["stops"], "link": link, "mock": True,
        })
    flights.sort(key=lambda f: f["price"])
    for number, flight in enumerate(flights[:6]):
        flight["id"] = number
    return flights[:6]


def mock_search_hotels(req):
    city = resolve_city(req["destination"])
    nights = tp.nights_of(req)
    rooms = max(1, math.ceil(req["adults"] / 2))
    hotels = []
    for item in HOTELS[city][:8]:
        price = item["price_per_night"] * nights * rooms * _rate() * _jitter(item["name"], req["checkin"])
        hotels.append({
            "id": len(hotels), "name": item["name"], "rating": item["rating"], "reviews": item["reviews"],
            "price": round(price, 2), "lat": item["lat"], "lon": item["lon"], "mock": True,
            "link": (f"https://www.booking.com/searchresults.html?ss={quote(item['name'])}"
                     f"&checkin={req['checkin']}&checkout={req['checkout']}&group_adults={req['adults']}"),
        })
    return hotels


def _wrap(real, mock, label):
    def search(req):
        if MODE == "on" or (MODE == "auto" and not tp.RAPIDAPI_KEY):
            return mock(req)
        try:
            return real(req)
        except Exception as exc:
            if MODE != "auto":
                raise
            try:
                result = mock(req)
            except Exception:
                raise exc          # the offline data cannot help either: report the original problem
            log.warning("%s: real API failed (%s); using offline dataset", label, exc)
            return result
    return search


def install():
    """Replace the searches inside travel_planner_multiagent (the agents look them up at call time)."""
    if MODE == "off" or getattr(tp, "_mock_installed", False):
        return MODE
    tp.search_flights = _wrap(tp.search_flights, mock_search_flights, "flights")
    tp.search_hotels = _wrap(tp.search_hotels, mock_search_hotels, "hotels")
    tp._mock_installed = True
    return MODE

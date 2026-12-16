"""Generates the simulated dataset (seeded, so the output is always identical).

    python mock_data/generate.py

Writes cities.json, flights.json (50 routes x 6 round-trip options), hotels.json (14 cities x 10 hotels)
and trips.json (50 ready-to-run trip requests with a difficulty label, for evaluation).
All prices are in USD and are SIMULATED: airlines, schedules and hotels are not real offers.
"""
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).parent
LOWCOST = ["Ryanair", "easyJet", "Vueling", "Transavia", "Wizz Air"]
HUBS = ["Turkish Airlines", "Emirates", "Qatar Airways", "Lufthansa", "KLM", "Air France"]

# name: (iata, lat, lon, country, hotel price level per room per night in USD, local carriers, aliases)
RAW = {
    "Casablanca": ("CMN", 33.5731, -7.5898, "MA", 55, ["Royal Air Maroc"], ["casablanca", "casa", "cmn"]),
    "Marrakech": ("RAK", 31.6295, -7.9811, "MA", 50, ["Royal Air Maroc"], ["marrakech", "marrakesh", "rak"]),
    "Paris": ("CDG", 48.8566, 2.3522, "FR", 150, ["Air France", "Transavia"], ["paris", "cdg", "ory"]),
    "Madrid": ("MAD", 40.4168, -3.7038, "ES", 100, ["Iberia", "Vueling"], ["madrid", "mad"]),
    "Barcelona": ("BCN", 41.3874, 2.1686, "ES", 115, ["Vueling", "Iberia"], ["barcelona", "bcn"]),
    "Rome": ("FCO", 41.9028, 12.4964, "IT", 120, ["ITA Airways"], ["rome", "roma", "fco"]),
    "London": ("LHR", 51.5072, -0.1276, "GB", 170, ["British Airways", "easyJet"], ["london", "lhr", "lgw"]),
    "Lisbon": ("LIS", 38.7223, -9.1393, "PT", 95, ["TAP Air Portugal"], ["lisbon", "lisboa", "lis"]),
    "Istanbul": ("IST", 41.0082, 28.9784, "TR", 75, ["Turkish Airlines", "Pegasus"], ["istanbul", "ist"]),
    "Dubai": ("DXB", 25.2048, 55.2708, "AE", 130, ["Emirates", "flydubai"], ["dubai", "dxb"]),
    "Amsterdam": ("AMS", 52.3676, 4.9041, "NL", 150, ["KLM", "Transavia"], ["amsterdam", "ams"]),
    "Berlin": ("BER", 52.52, 13.405, "DE", 95, ["Lufthansa", "Eurowings"], ["berlin", "ber"]),
    "New York": ("JFK", 40.7128, -74.006, "US", 220, ["Delta", "JetBlue"], ["new york", "nyc", "jfk"]),
    "Tokyo": ("HND", 35.6762, 139.6503, "JP", 130, ["Japan Airlines", "ANA"], ["tokyo", "hnd", "nrt"]),
}
CITIES = {n: dict(zip(("iata", "lat", "lon", "country", "hotel_level", "carriers", "aliases"), v)) for n, v in RAW.items()}


def build_routes():
    routes = [("Casablanca", d) for d in CITIES if d != "Casablanca"]            # 13
    routes += [(d, "Casablanca") for d in CITIES if d != "Casablanca"]           # 13
    routes += [("Marrakech", d) for d in ["Paris", "Madrid", "Barcelona", "London", "Rome", "Lisbon", "Istanbul", "Dubai"]]  # 8
    routes += [("Paris", d) for d in ["Rome", "Madrid", "Barcelona", "London", "Lisbon", "Amsterdam", "Berlin",
                                      "Istanbul", "New York", "Tokyo"]]          # 10
    routes += [("London", d) for d in ["Paris", "Rome", "Madrid", "New York", "Dubai", "Tokyo"]]  # 6
    assert len(routes) == 50 and len(set(routes)) == 50
    return routes


def km_between(a, b):
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dl = math.radians(b["lon"] - a["lon"])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def make_flights(rng, o, d):
    """6 round-trip options for one route. price_pp = round-trip price per adult, economy, USD."""
    km = km_between(o, d)
    base = 70 + 0.075 * km
    fly = km / 800 * 60 + 35                       # minutes in the air for one leg
    pool = list(dict.fromkeys(o["carriers"] + d["carriers"] + (LOWCOST if km < 3500 else []) + HUBS))
    weights = [0.4, 0.45, 0.15] if km < 6000 else [0.1, 0.65, 0.25]
    options = []
    for airline in rng.sample(pool, 6):
        stops = rng.choices([0, 1, 2], weights)[0]
        factor = {0: 1.15, 1: 0.95, 2: 0.8}[stops] * rng.uniform(0.85, 1.3)
        clock = lambda: f"{rng.choice([6, 7, 8, 9, 11, 13, 15, 17, 19, 21]):02d}:{rng.choice(['00', '15', '30', '45'])}"
        options.append({
            "airline": airline, "price_pp": round(base * factor, 2), "stops": stops,
            "leg_minutes": round(fly + stops * rng.randint(80, 190)),
            "out_dep": clock(), "ret_dep": clock(),
        })
    return sorted(options, key=lambda f: f["price_pp"])


BRANDS = ["Aurora", "Belvedere", "Cedar House", "Dune", "Estrella", "Fjord", "Grand Meridian", "Harbor Lights",
          "Iris", "Juniper", "Kasbah", "Luna", "Maison Verte", "Nomad", "Olive Garden", "Panorama"]
KINDS = ["Hotel", "Suites", "Inn", "Residence"]
TIERS = [("budget", 0.5, 0.7, 6.9, 7.8), ("mid", 0.9, 1.2, 7.8, 8.6), ("upscale", 1.6, 2.6, 8.5, 9.4)]


def make_hotels(rng, name, city):
    hotels = []
    for brand in rng.sample(BRANDS, 10):
        tier = rng.choices(TIERS, [3, 5, 2])[0]
        hotels.append({
            "name": f"{brand} {rng.choice(KINDS)} {name}",
            "rating": round(rng.uniform(tier[3], tier[4]), 1),
            "reviews": rng.randint(200, 9000),
            "price_per_night": round(city["hotel_level"] * rng.uniform(tier[1], tier[2])),
            "lat": round(city["lat"] + rng.uniform(-0.04, 0.04), 5),
            "lon": round(city["lon"] + rng.uniform(-0.05, 0.05), 5),
            "tier": tier[0],
        })
    rng.shuffle(hotels)                             # API-like order: not sorted by price
    return hotels


INTERESTS = [["culture", "food"], ["history", "walking"], ["beach", "relaxation"], ["nightlife", "food"],
             ["museums", "architecture"], ["nature", "photography"], ["shopping", "food"], ["family", "parks"]]
DIFFICULTY = ["easy", "easy", "medium", "tight", "easy", "medium", "infeasible", "tight", "medium", "easy"]
FACTOR = {"easy": 2.2, "medium": 1.5, "tight": 1.15, "infeasible": 0.55}
DAILY_SPEND = 40   # same constant as travel_planner_multiagent.py


def make_trips(rng, routes, flights, hotels):
    trips = []
    for i, (o, d) in enumerate(routes):
        start = date(2027, 1, 10) + timedelta(days=(i * 3) % 150)
        nights = rng.randint(3, 6)
        adults = rng.choice([1, 2, 2, 2, 3, 4])
        children = rng.choice([0, 0, 0, 1, 2]) if adults >= 2 else 0
        interests = INTERESTS[7] if children else rng.choice(INTERESTS[:7])
        pax, rooms = adults + children, math.ceil(adults / 2)
        cheapest = (flights[(o, d)][0]["price_pp"] * (adults + 0.75 * children)
                    + min(h["price_per_night"] for h in hotels[d]) * nights * rooms
                    + DAILY_SPEND * pax * nights)
        level = DIFFICULTY[i % len(DIFFICULTY)]
        budget = max(100, round(cheapest * FACTOR[level] / 50) * 50)
        ci, co = start.isoformat(), (start + timedelta(days=nights)).isoformat()
        kids = f", {children} child{'ren' if children > 1 else ''}" if children else ""
        trips.append({
            "id": f"trip_{i + 1:02d}", "difficulty": level,
            "request": {"origin": o, "destination": d, "checkin": ci, "checkout": co, "adults": adults,
                        "children": children, "budget": budget, "interests": interests, "cabin_class": "economy"},
            "message": f"{o} to {d}, {ci} to {co}, {adults} adult{'s' if adults > 1 else ''}{kids}, "
                       f"budget {budget}, {' and '.join(interests)}",
            "expected": {"feasible": level != "infeasible", "approx_min_cost_usd": round(cheapest)},
        })
    return trips


def main():
    rng = random.Random(2027)
    routes = build_routes()
    flights = {r: make_flights(rng, CITIES[r[0]], CITIES[r[1]]) for r in routes}
    hotels = {name: make_hotels(rng, name, city) for name, city in CITIES.items()}
    trips = make_trips(rng, routes, flights, hotels)
    meta = {"simulated": True, "currency": "USD", "note": "Fictional data for offline testing; not real offers."}
    dump = lambda name, obj: (OUT / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
    dump("cities.json", {"meta": meta, "cities": CITIES})
    dump("flights.json", {"meta": meta, "routes": [{"origin": o, "destination": d, "flights": f} for (o, d), f in flights.items()]})
    dump("hotels.json", {"meta": meta, "hotels": hotels})
    dump("trips.json", {"meta": meta, "trips": trips})
    print(f"{len(routes)} routes, {sum(map(len, flights.values()))} flights, {sum(map(len, hotels.values()))} hotels, {len(trips)} trips")


if __name__ == "__main__":
    main()

"""AI Travel Planner - multi-agent version.

Architecture (LangGraph):
  intake -> supervisor <-> { flight_agent, hotel_agent, activity_agent, planner_agent, critic_agent } -> writer_agent

* supervisor_agent  LLM router: picks which specialist runs next and loops until the plan is approved.
* flight / hotel / activity agents  LLM agents with tools (ReAct loop): they decide which tool to call,
  inspect results, retry with alternatives, and react to critic feedback.
* planner_agent     deterministic specialist: builds packages, costs them, schedules days.
* critic_agent      hard checks + LLM review; sends concrete instructions back to specific agents (max 2 rounds).
"""
import os
import json
import math
import time
import getpass
from datetime import date, datetime, timedelta
from typing import TypedDict
from urllib.parse import quote

import requests
import gradio as gr
from langgraph.graph import StateGraph, END

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "")
CURRENCY = os.getenv("CURRENCY", "MAD")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

SKY_HOST = "sky-scrapper.p.rapidapi.com"
BOOKING_HOST = "booking-com15.p.rapidapi.com"

DAILY_SPEND = 40
DAY_START = 9 * 60 + 30
DAY_END = 19 * 60
LUNCH_START = 12 * 60 + 30
LUNCH_LENGTH = 60
AIRPORT_BUFFER = 180
TRAVEL_KMH = 20
CITY_RADIUS_KM = 30
CABINS = ("economy", "premium_economy", "business", "first")
REQUIRED = ("origin", "destination", "checkin", "checkout", "budget")
SEARCH_KEYS = ("origin", "destination", "checkin", "checkout", "adults", "children", "cabin_class")


def num(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_text(content):
    if isinstance(content, list):
        return " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    return str(content)


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def nights_of(req):
    return (date.fromisoformat(req["checkout"]) - date.fromisoformat(req["checkin"])).days


def hm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def cell(value):
    return str(value).replace("|", "/")


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def api_get(host, path, params):
    response = requests.get(
        f"https://{host}{path}",
        headers={"X-RapidAPI-Key": RAPIDAPI_KEY, "X-RapidAPI-Host": host},
        params={k: v for k, v in params.items() if v not in (None, "")},
        timeout=45,
    )
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, dict) and payload.get("status") is False:
        raise RuntimeError(str(payload.get("message", payload))[:300])
    return payload.get("data", payload) if isinstance(payload, dict) else payload


def find_list(data, keys):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            if isinstance(data.get(key), list):
                return data[key]
        for value in data.values():
            found = find_list(value, keys)
            if found:
                return found
    return []


def ollama_json(system, user):
    response = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.1},
        },
        timeout=180,
    )
    response.raise_for_status()
    return json.loads(response.json()["message"]["content"])


def geocode(query):
    time.sleep(1.1)
    response = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1},
        headers={"User-Agent": "travel-planner-demo"},
        timeout=20,
    )
    response.raise_for_status()
    rows = response.json()
    return (float(rows[0]["lat"]), float(rows[0]["lon"])) if rows else None


def find_airport(query):
    data = api_get(SKY_HOST, "/api/v1/flights/searchAirport", {"query": query, "locale": "en-US"})
    for item in find_list(data, ["results"]):
        if isinstance(item, dict) and item.get("skyId") and item.get("entityId"):
            return item["skyId"], item["entityId"]
    raise ValueError(f"No airport found for {query}")


def search_flights(req):
    origin_sky, origin_entity = find_airport(req["origin"])
    dest_sky, dest_entity = find_airport(req["destination"])
    data = api_get(SKY_HOST, "/api/v2/flights/searchFlights", {
        "originSkyId": origin_sky, "destinationSkyId": dest_sky,
        "originEntityId": origin_entity, "destinationEntityId": dest_entity,
        "date": req["checkin"], "returnDate": req["checkout"],
        "cabinClass": req["cabin_class"], "adults": req["adults"],
        "childrens": req["children"], "infants": 0, "sortBy": "best",
        "currency": CURRENCY, "market": "en-US", "countryCode": "US",
    })
    context = data.get("context", {}) if isinstance(data, dict) else {}
    for _ in range(5):
        if context.get("status") != "incomplete" or not context.get("sessionId"):
            break
        time.sleep(2)
        data = api_get(SKY_HOST, "/api/v2/flights/searchIncomplete", {"sessionId": context["sessionId"]})
        context = data.get("context", {}) if isinstance(data, dict) else {}
    link = (
        f"https://www.skyscanner.net/transport/flights/{origin_sky.lower()}/{dest_sky.lower()}/"
        f"{req['checkin'][2:].replace('-', '')}/{req['checkout'][2:].replace('-', '')}/"
        f"?adults={req['adults']}&children={req['children']}"
    )
    flights = []
    for item in find_list(data, ["itineraries"]):
        legs = item.get("legs") or []
        price = (item.get("price") or {}).get("raw")
        if price is None or not legs:
            continue
        carriers = (legs[0].get("carriers") or {}).get("marketing") or []
        flights.append({
            "airline": ", ".join(c.get("name", "") for c in carriers) or "n/a",
            "price": float(price),
            "out_departure": legs[0].get("departure"),
            "out_arrival": legs[0].get("arrival"),
            "ret_departure": legs[-1].get("departure") if len(legs) > 1 else None,
            "ret_arrival": legs[-1].get("arrival") if len(legs) > 1 else None,
            "minutes": sum(leg.get("durationInMinutes") or 0 for leg in legs),
            "stops": sum(leg.get("stopCount") or 0 for leg in legs),
            "link": item.get("deeplink") or link,
        })
    flights.sort(key=lambda f: f["price"])
    for number, flight in enumerate(flights[:6]):
        flight["id"] = number
    return flights[:6]


def search_hotels(req):
    data = api_get(BOOKING_HOST, "/api/v1/hotels/searchDestination", {"query": req["destination"]})
    places = find_list(data, ["destinations", "results"])
    if not places:
        raise ValueError(f"No hotel destination found for {req['destination']}")
    place = next((p for p in places if "city" in str(p.get("dest_type", "")).lower()), places[0])
    params = {
        "dest_id": place.get("dest_id"), "search_type": place.get("search_type"),
        "arrival_date": req["checkin"], "departure_date": req["checkout"],
        "adults": req["adults"], "room_qty": max(1, math.ceil(req["adults"] / 2)),
        "page_number": 1, "units": "metric", "languagecode": "en-us", "currency_code": CURRENCY,
    }
    if req["children"]:
        params["children_age"] = ",".join(["8"] * req["children"])
    data = api_get(BOOKING_HOST, "/api/v1/hotels/searchHotels", params)
    hotels = []
    for item in find_list(data, ["hotels", "result", "results"]):
        prop = item.get("property") or item
        gross = (prop.get("priceBreakdown") or item.get("priceBreakdown") or {}).get("grossPrice")
        price = num(gross.get("value") if isinstance(gross, dict) else gross, None)
        if not prop.get("name") or price is None:
            continue
        hotels.append({
            "id": len(hotels),
            "name": prop["name"],
            "rating": num(prop.get("reviewScore"), 0),
            "reviews": prop.get("reviewCount"),
            "price": price,
            "lat": num(prop.get("latitude"), None),
            "lon": num(prop.get("longitude"), None),
            "link": (
                f"https://www.booking.com/searchresults.html?ss={quote(prop['name'])}"
                f"&checkin={req['checkin']}&checkout={req['checkout']}&group_adults={req['adults']}"
            ),
        })
        if len(hotels) == 8:
            break
    return hotels


def new_activity(name, spot, hours=1.5, cost=0.0, interest="user request"):
    return {"name": name, "interest": interest, "hours": hours, "cost": cost, "lat": spot[0], "lon": spot[1]}


def suggest_activities(req, count, avoid, center):
    system = (
        "You are a local travel expert. Suggest real, well-known places and activities. "
        'Return ONLY JSON: {"activities": [{"name": "...", "interest": "...", '
        '"duration_hours": 1.5, "cost_per_person": 0}]}. '
        "Names must be specific real places in the destination. "
        f"cost_per_person is a rough entry price in {CURRENCY}, 0 if free."
    )
    user = (
        f"Destination: {req['destination']}. Interests: {', '.join(req['interests']) or 'general sightseeing'}. "
        f"Give {count + 3} activities. Do not repeat: {json.dumps(avoid)}"
    )
    known = {a.lower() for a in avoid}
    found = []
    for item in ollama_json(system, user).get("activities", []):
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip() or name.lower() in known:
            continue
        spot = geocode(f"{name}, {req['destination']}")
        if not spot or (center and distance_km(center, spot) > CITY_RADIUS_KM):
            continue
        known.add(name.lower())
        found.append(new_activity(
            name.strip(), spot,
            min(4.0, max(0.5, num(item.get("duration_hours"), 1.5))),
            max(0.0, num(item.get("cost_per_person"), 0.0)),
            str(item.get("interest") or "sightseeing"),
        ))
        if len(found) == count:
            break
    return found


def costs(state, flight, hotel):
    req = state["request"]
    travelers = req["adults"] + req["children"]
    activities = round(sum(a["cost"] for a in state["activities"]) * travelers, 2)
    daily = DAILY_SPEND * travelers * nights_of(req)
    total = round(flight["price"] + hotel["price"] + activities + daily, 2)
    return {"flights": flight["price"], "hotel": hotel["price"], "activities": activities, "daily": daily, "total": total}


def arrival_minutes(flight, day):
    try:
        arrival = datetime.fromisoformat(flight["out_arrival"])
    except (TypeError, ValueError):
        return 0
    if arrival.date() > day:
        return DAY_END
    if arrival.date() < day:
        return 0
    return arrival.hour * 60 + arrival.minute


def schedule(state, selected):
    req = state["request"]
    start = date.fromisoformat(req["checkin"])
    hotel = selected["hotel"]
    queue = list(state["activities"])
    home = (hotel["lat"], hotel["lon"]) if hotel["lat"] is not None and hotel["lon"] is not None else None
    home = home or state.get("center") or ((queue[0]["lat"], queue[0]["lon"]) if queue else (0, 0))
    ordered, position = [], home
    while queue:
        nearest = min(queue, key=lambda a: distance_km(position, (a["lat"], a["lon"])))
        queue.remove(nearest)
        ordered.append(nearest)
        position = (nearest["lat"], nearest["lon"])
    days = []
    for index in range(nights_of(req)):
        day = start + timedelta(days=index)
        clock = DAY_START
        if index == 0:
            clock = max(clock, arrival_minutes(selected["flight"], day) + AIRPORT_BUFFER)
        position, items, lunch_done = home, [], clock > LUNCH_START + 120
        while ordered:
            if not lunch_done and clock >= LUNCH_START:
                items.append({"type": "lunch", "name": "Lunch break", "start": clock,
                              "end": clock + LUNCH_LENGTH, "travel": 0, "km": 0})
                clock += LUNCH_LENGTH
                lunch_done = True
            activity = ordered[0]
            km = distance_km(position, (activity["lat"], activity["lon"]))
            travel = round(km * 60 / TRAVEL_KMH) + 5
            begin = clock + travel
            end = begin + round(activity["hours"] * 60)
            if end > DAY_END:
                break
            items.append({"type": "activity", "name": activity["name"], "interest": activity["interest"],
                          "start": begin, "end": end, "travel": travel, "km": round(km, 1),
                          "cost": activity["cost"]})
            ordered.pop(0)
            clock = end
            position = (activity["lat"], activity["lon"])
        days.append({"date": day.isoformat(), "items": items})
    return days, ordered


def count_conflicts(days):
    total = 0
    for day in days:
        previous_end = 0
        for item in day["items"]:
            if item["start"] - item["travel"] < previous_end:
                total += 1
            if item["end"] > DAY_END:
                total += 1
            previous_end = item["end"]
    return total


def budget_agent(state):
    flights, hotels = state.get("flights") or [], state.get("hotels") or []
    if not flights or not hotels:
        return {"packages": [], "selected": None}
    budget = state["request"]["budget"]
    rows = [(f, h, costs(state, f, h)["total"]) for f in flights for h in hotels]
    pool = [r for r in rows if r[2] <= budget] or rows
    picks = [
        ("Best rated hotel", max(pool, key=lambda r: (r[1]["rating"], -r[2]))),
        ("Cheapest", min(rows, key=lambda r: r[2])),
        ("Fastest flight", min(pool, key=lambda r: (r[0]["minutes"], r[2]))),
    ]
    packages, seen = [], set()
    for label, (flight, hotel, _) in picks:
        if (flight["id"], hotel["id"]) not in seen:
            seen.add((flight["id"], hotel["id"]))
            packages.append({"label": label, "flight": flight, "hotel": hotel})
    choice = min(max(state.get("choice", 1), 1), len(packages))
    return {"packages": packages, "choice": choice, "selected": {**packages[choice - 1], "number": choice}}


def route_agent(state):
    selected = state.get("selected")
    if not selected:
        return {"days": [], "unscheduled": [], "conflicts": 0}
    days, left = schedule(state, selected)
    kept = [a for a in state["activities"] if a not in left]
    return {"days": days, "unscheduled": [a["name"] for a in left], "conflicts": count_conflicts(days),
            "activities": kept}


def writer_agent(state):
    req = state["request"]
    travelers = req["adults"] + req["children"]
    lines = [
        f"# Trip plan: {req['destination']}",
        f"**Route:** {req['origin']} → {req['destination']} | **Dates:** {req['checkin']} to {req['checkout']} "
        f"({nights_of(req)} nights) | **Travelers:** {req['adults']} adults, {req['children']} children",
        f"**Maximum budget:** {req['budget']:.2f} {CURRENCY} | **Interests:** {', '.join(req['interests']) or 'general sightseeing'}",
        "",
        f"## Flight options (source: Sky-Scrapper via RapidAPI, retrieved {state.get('flights_at')})",
    ]
    if state.get("flight_error"):
        lines.append(f"Flight search failed: {state['flight_error']}")
    if state.get("flights"):
        lines += ["| # | Airline | Price | Outbound | Return | Duration | Stops | Link |", "|---|---|---|---|---|---|---|---|"]
        for f in state["flights"]:
            lines.append(
                f"| {f['id'] + 1} | {cell(f['airline'])} | {f['price']:.2f} {CURRENCY} | {f['out_departure']} → {f['out_arrival']} | "
                f"{f['ret_departure']} → {f['ret_arrival']} | {f['minutes'] // 60}h{f['minutes'] % 60:02d} | {f['stops']} | [search]({f['link']}) |"
            )
    lines += ["", f"## Hotel options (source: Booking.com via RapidAPI, retrieved {state.get('hotels_at')})"]
    if state.get("hotel_error"):
        lines.append(f"Hotel search failed: {state['hotel_error']}")
    if state.get("hotels"):
        lines += ["| # | Hotel | Rating | Total stay price | Link |", "|---|---|---|---|---|"]
        for h in state["hotels"]:
            lines.append(f"| {h['id'] + 1} | {cell(h['name'])} | {h['rating']} | {h['price']:.2f} {CURRENCY} | [search]({h['link']}) |")

    selected = state.get("selected")
    reply = "I could not build packages because flights or hotels are missing. Say 'search again' to retry."
    if selected:
        lines += ["", "## Packages (flight + hotel + activities + daily spending)",
                  "| # | Package | Flight | Hotel | Total | Budget |", "|---|---|---|---|---|---|"]
        for number, p in enumerate(state["packages"], 1):
            c = costs(state, p["flight"], p["hotel"])
            status = "within" if c["total"] <= req["budget"] else f"over by {c['total'] - req['budget']:.2f}"
            lines.append(
                f"| {number} | {p['label']} | {cell(p['flight']['airline'])} #{p['flight']['id'] + 1} | "
                f"{cell(p['hotel']['name'])} | {c['total']:.2f} {CURRENCY} | {status} |"
            )
        c = costs(state, selected["flight"], selected["hotel"])
        gap = req["budget"] - c["total"]
        verdict = f"{gap:.2f} {CURRENCY} under budget" if gap >= 0 else f"OVER budget by {-gap:.2f} {CURRENCY}"
        lines += [
            "", f"## Selected package {selected['number']}: {selected['label']}", "",
            f"- Flights ({travelers} travelers, round trip): {c['flights']:.2f} {CURRENCY}",
            f"- Hotel ({nights_of(req)} nights): {c['hotel']:.2f} {CURRENCY}",
            f"- Activities (estimates, {travelers} travelers): {c['activities']:.2f} {CURRENCY}",
            f"- Meals and local transport ({DAILY_SPEND} {CURRENCY} per person per day, estimate): {c['daily']:.2f} {CURRENCY}",
            f"- **Total: {c['total']:.2f} {CURRENCY}** vs budget {req['budget']:.2f} {CURRENCY} ({verdict})",
            "", "## Daily itinerary (hotel: " + cell(selected["hotel"]["name"]) + ")",
        ]
        for number, day in enumerate(state["days"], 1):
            lines += ["", f"### Day {number} — {day['date']}"]
            if number == 1 and arrival_minutes(selected["flight"], date.fromisoformat(day["date"])):
                lines.append(f"- Flight arrives at {hm(arrival_minutes(selected['flight'], date.fromisoformat(day['date'])))}; activities start after a {AIRPORT_BUFFER // 60} h buffer.")
            if not day["items"]:
                lines.append("- Free day")
            for item in day["items"]:
                if item["type"] == "lunch":
                    lines.append(f"- {hm(item['start'])}–{hm(item['end'])} Lunch break")
                else:
                    lines.append(
                        f"- {hm(item['start'])}–{hm(item['end'])} **{item['name']}** ({item['interest']}); "
                        f"{item['km']} km, about {item['travel']} min from the previous stop; est. {item['cost']:.2f} {CURRENCY} per person"
                    )
        lines += ["", "## Schedule checks", f"- Schedule conflicts detected: {state['conflicts']}"]
        if state["unscheduled"]:
            lines.append("- Not scheduled (removed and not counted in the budget): " + ", ".join(state["unscheduled"]))
        reply = (
            f"Plan ready. Package {selected['number']} ({selected['label']}) costs {c['total']:.2f} {CURRENCY}: {verdict}. "
            f"Schedule conflicts: {state['conflicts']}. You can ask me to pick another package, add or remove activities, "
            "or change dates, budget, travelers or interests."
        )
    lines += [
        "", "## Sources and notes",
        f"- Activities: suggested by a local LLM, located with OpenStreetMap Nominatim (retrieved {state.get('activities_at')}); costs are rough estimates and opening hours are not verified.",
        "- Distances are straight lines; travel times assume an average of " + str(TRAVEL_KMH) + " km/h plus 5 minutes.",
        "- Flight and hotel prices are search snapshots, not bookings; the links are search links.",
    ]
    lines += [f"- {n}" for n in state.get("notes") or []]
    return {"itinerary": "\n".join(lines), "reply": reply}


MAX_STEPS = 20        # hard cap on supervisor decisions per user message
MAX_REVISIONS = 2     # how many times the critic may send work back
MAX_AGENT_TURNS = 6   # tool calls one agent may make per run
RESEARCHERS = ("flight_agent", "hotel_agent", "activity_agent")
WORKERS = RESEARCHERS + ("planner_agent", "critic_agent", "writer_agent")


class TravelState(TypedDict, total=False):
    message: str
    history: list
    request: dict
    route: str
    reply: str
    notes: list
    add: list
    remove: list
    choice: int
    flights: list
    hotels: list
    flight_error: str
    hotel_error: str
    flights_at: str
    hotels_at: str
    activities: list
    activities_at: str
    center: tuple
    target: int
    packages: list
    selected: dict
    days: list
    unscheduled: list
    conflicts: int
    itinerary: str
    # multi-agent coordination
    status: dict      # agent name -> "done" | "stale"
    critic: str       # "pending" | "approved"
    revisions: int
    feedback: dict    # agent name -> instruction from the critic
    trace: list       # human-readable log of what each agent did
    steps: int
    next: str


# ---------------------------------------------------------------- shared helpers

def finish(state, name, summary, **data):
    """Mark an agent as done, clear feedback addressed to it, and log what it did."""
    status = {**(state.get("status") or {}), name: "done"}
    feedback = {k: v for k, v in (state.get("feedback") or {}).items() if k != name}
    trace = (state.get("trace") or []) + [f"**{name}**: {summary}"]
    return {**data, "status": status, "feedback": feedback, "trace": trace}


def run_agent(role, goal, tools, context):
    """Generic tool-using agent (ReAct style). The LLM picks a tool, sees the result,
    and keeps going until it calls `finish` or runs out of turns."""
    catalog = "\n".join(f"- {fn.__doc__}" for fn in tools.values())
    system = (
        f"You are the {role} in a team of travel-planning agents. {goal}\n"
        f"Available tools:\n{catalog}\n- finish(summary): call this when your work is done.\n"
        'Reply ONLY with JSON: {"thought": "short reasoning", "tool": "<tool name>", "args": {}}. '
        "Call exactly one tool per reply and use each observation to decide your next move."
    )
    transcript, used = [context], []
    for _ in range(MAX_AGENT_TURNS):
        try:
            out = ollama_json(system, "\n\n".join(transcript))
        except Exception as exc:
            return f"stopped early (LLM error: {exc})", used
        name = str(out.get("tool", ""))
        args = out.get("args") if isinstance(out.get("args"), dict) else {}
        if name == "finish":
            return str(args.get("summary") or out.get("thought") or "done"), used
        tool = tools.get(name)
        if tool is None:
            observation = f"Unknown tool '{name}'. Use one of: {', '.join(tools)}, finish."
        else:
            used.append(name)
            try:
                observation = str(tool(**args))
            except Exception as exc:
                observation = f"Tool error: {exc}"
        transcript.append(f"Action: {name}({json.dumps(args)})\nObservation: {observation[:700]}")
    return "stopped at the turn limit", used


def tools_note(used):
    return f" [tools: {', '.join(used) or 'none'}]"


def renumber(items):
    for number, item in enumerate(items):
        item["id"] = number
    return items


# ---------------------------------------------------------------- intake agent

def intake_agent(state):
    old = state.get("request") or {"adults": 1, "children": 0, "cabin_class": "economy", "interests": []}
    system = (
        f"You manage a travel planning chat. Today is {date.today().isoformat()}. Currency: {CURRENCY}. "
        'Return ONLY JSON with two keys: "changes" and "answer". '
        '"changes" may contain only fields the user wants to set or change: origin (city), destination (city), '
        "checkin and checkout (YYYY-MM-DD), adults (int), children (int), "
        "budget (number, maximum total for all travelers), interests (list of strings), "
        "cabin_class (economy, premium_economy, business or first), add_activities (list of place names), "
        "remove_activities (list of place names or keywords), package_choice (int, number of a package), "
        "refresh (true if the user wants new live prices). "
        '"answer" replies to a question about the current plan using only the plan below, '
        "or is an empty string if the message is not a question. Never invent prices or availability."
    )
    history = [{"role": m["role"], "content": as_text(m["content"])[:500]} for m in state.get("history", [])[-6:]]
    user = (
        f"Current request: {json.dumps(old)}\n"
        f"Current plan:\n{(state.get('itinerary') or 'none yet')[:6000]}\n"
        f"Recent conversation: {json.dumps(history)}\n"
        f"User message: {state['message']}"
    )
    try:
        out = ollama_json(system, user)
    except Exception as exc:
        return {"reply": f"Ollama error: {exc}", "route": "end"}
    changes = out.get("changes") if isinstance(out.get("changes"), dict) else {}
    answer = out.get("answer") if isinstance(out.get("answer"), str) else ""

    new = dict(old)
    for key in ("origin", "destination"):
        if isinstance(changes.get(key), str) and changes[key].strip():
            new[key] = changes[key].strip()
    if changes.get("cabin_class") in CABINS:
        new["cabin_class"] = changes["cabin_class"]
    for key in ("checkin", "checkout"):
        if changes.get(key):
            try:
                new[key] = date.fromisoformat(str(changes[key])).isoformat()
            except ValueError:
                return {"reply": f"I could not read the date '{changes[key]}'. Please use YYYY-MM-DD.", "route": "end"}
    for key, minimum in (("adults", 1), ("children", 0)):
        if key in changes:
            new[key] = max(minimum, int(num(changes[key], new[key])))
    if num(changes.get("budget"), 0) > 0:
        new["budget"] = num(changes["budget"], 0)
    if isinstance(changes.get("interests"), list):
        new["interests"] = [str(x).lower() for x in changes["interests"]]
    if new.get("checkin") and new.get("checkout"):
        if new["checkout"] <= new["checkin"]:
            return {"reply": "The return date must be after the departure date.", "route": "end"}
        if new["checkin"] < date.today().isoformat():
            return {"reply": "The departure date is in the past.", "route": "end"}
    missing = [k for k in REQUIRED if not new.get(k)]
    if missing:
        return {"request": new, "reply": "I still need: " + ", ".join(missing) + ".", "route": "end"}

    add = [str(x) for x in changes.get("add_activities") or [] if str(x).strip()]
    remove = [str(x) for x in changes.get("remove_activities") or [] if str(x).strip()]
    choice = int(num(changes.get("package_choice"), state.get("choice", 1)))
    update = {"request": new, "add": add, "remove": remove, "notes": [], "choice": choice,
              "route": "supervisor", "trace": [], "steps": 0, "revisions": 0, "feedback": {}, "critic": "pending"}

    # Decide which agents' earlier work is now out of date.
    status = dict(state.get("status") or {})
    incomplete = any(status.get(w) != "done" for w in RESEARCHERS + ("planner_agent",))
    search_changed = any(new.get(k) != old.get(k) for k in SEARCH_KEYS) or bool(changes.get("refresh"))
    interests_changed = new["interests"] != old.get("interests")
    nights_changed = bool(old.get("checkin") and old.get("checkout")) and nights_of(new) != nights_of(old)
    stale = []
    if search_changed:
        stale += ["flight_agent", "hotel_agent", "planner_agent"]
        update["choice"] = 1
        if new.get("destination") != old.get("destination") or interests_changed:
            update.update({"activities": [], "center": None})
            stale.append("activity_agent")
        elif nights_changed:
            stale.append("activity_agent")
    elif interests_changed:
        update["activities"] = []
        stale += ["activity_agent", "planner_agent"]
    elif add or remove:
        stale += ["activity_agent", "planner_agent"]
    elif new.get("budget") != old.get("budget") or choice != state.get("choice", 1):
        stale.append("planner_agent")

    if not stale and not incomplete:
        return {**update, "route": "end",
                "reply": answer or "I did not find anything to change. Tell me what to modify or ask a question."}
    update["status"] = {**status, **{w: "stale" for w in stale}}
    return update


# ---------------------------------------------------------------- specialist agents (LLM + tools)

def flight_summary(flights):
    if not flights:
        return "No flights."
    cheapest = min(flights, key=lambda f: f["price"])
    fastest = min(flights, key=lambda f: f["minutes"])
    return (f"{len(flights)} options. Cheapest {cheapest['price']:.0f} {CURRENCY} ({cheapest['stops']} stops, "
            f"{cheapest['airline']}); fastest {fastest['minutes'] // 60}h{fastest['minutes'] % 60:02d} "
            f"for {fastest['price']:.0f} {CURRENCY}.")


def flight_agent(state):
    req = state["request"]
    box = {"flights": list(state.get("flights") or []), "error": state.get("flight_error", ""), "tried": False}

    def search(origin: str = "", destination: str = ""):
        """search_flights(origin, destination): live round-trip search. Both arguments are optional; pass an
        alternative nearby airport city only if the default search fails or returns nothing."""
        box["tried"] = True
        try:
            box["flights"] = search_flights({**req, "origin": origin or req["origin"],
                                             "destination": destination or req["destination"]})
            box["error"] = ""
        except Exception as exc:
            box["flights"], box["error"] = [], str(exc)
            return f"Search failed: {exc}"
        return flight_summary(box["flights"])

    def narrow(max_stops: int = 9, max_price: float = 1e9):
        """filter_flights(max_stops, max_price): keep only flights within these limits."""
        kept = [f for f in box["flights"] if f["stops"] <= int(max_stops) and f["price"] <= float(max_price)]
        if not kept:
            return "No flight matches those limits; shortlist unchanged."
        box["flights"] = renumber(kept)
        return flight_summary(box["flights"])

    context = (
        f"Trip: {req['origin']} -> {req['destination']}, {req['checkin']} to {req['checkout']}, "
        f"{req['adults']} adults, {req['children']} children, cabin {req['cabin_class']}, "
        f"total trip budget {req['budget']} {CURRENCY}.\n"
        f"Current shortlist: {flight_summary(box['flights']) if box['flights'] else 'none yet'}\n"
        f"Critic feedback: {(state.get('feedback') or {}).get('flight_agent', 'none')}"
    )
    goal = ("Get a good shortlist of round-trip flights. Search first; if the search fails or is empty, try a "
            "nearby alternative airport city. Apply filters if the critic asked for cheaper or faster flights.")
    summary, used = run_agent("Flight Agent", goal, {"search_flights": search, "filter_flights": narrow}, context)
    if not box["flights"] and not box["tried"]:
        search()  # safety net if the model never searched
        used.append("search_flights(auto)")
    return finish(state, "flight_agent", summary + tools_note(used), flights=renumber(box["flights"]),
                  flight_error=box["error"], flights_at=now_iso())


def hotel_summary(hotels):
    if not hotels:
        return "No hotels."
    best = max(hotels, key=lambda h: h["rating"])
    return (f"{len(hotels)} hotels. Stay price {min(h['price'] for h in hotels):.0f}-"
            f"{max(h['price'] for h in hotels):.0f} {CURRENCY}; best rated: {best['name']} ({best['rating']}).")


def hotel_agent(state):
    req = state["request"]
    box = {"hotels": list(state.get("hotels") or []), "error": state.get("hotel_error", ""), "tried": False}

    def search(destination: str = ""):
        """search_hotels(destination): live Booking.com search. destination is optional; give a nearby
        area or neighbourhood name only if the default search fails or returns nothing."""
        box["tried"] = True
        try:
            box["hotels"] = search_hotels({**req, "destination": destination or req["destination"]})
            box["error"] = ""
        except Exception as exc:
            box["hotels"], box["error"] = [], str(exc)
            return f"Search failed: {exc}"
        return hotel_summary(box["hotels"])

    def narrow(min_rating: float = 0, max_price: float = 1e9):
        """filter_hotels(min_rating, max_price): keep hotels with at least this review score and at most this total stay price."""
        kept = [h for h in box["hotels"] if h["rating"] >= float(min_rating) and h["price"] <= float(max_price)]
        if not kept:
            return "No hotel matches those limits; shortlist unchanged."
        box["hotels"] = renumber(kept)
        return hotel_summary(box["hotels"])

    context = (
        f"Destination: {req['destination']}, {req['checkin']} to {req['checkout']} ({nights_of(req)} nights), "
        f"{req['adults']} adults, {req['children']} children, total trip budget {req['budget']} {CURRENCY} "
        f"(hotel should be a reasonable share of it).\n"
        f"Current shortlist: {hotel_summary(box['hotels']) if box['hotels'] else 'none yet'}\n"
        f"Critic feedback: {(state.get('feedback') or {}).get('hotel_agent', 'none')}"
    )
    goal = ("Get a good shortlist of hotels balancing rating and price. Search first; if the search fails or "
            "is empty, try a nearby area. Apply filters if the critic asked for cheaper or better hotels.")
    summary, used = run_agent("Hotel Agent", goal, {"search_hotels": search, "filter_hotels": narrow}, context)
    if not box["hotels"] and not box["tried"]:
        search()
        used.append("search_hotels(auto)")
    return finish(state, "hotel_agent", summary + tools_note(used), hotels=renumber(box["hotels"]),
                  hotel_error=box["error"], hotels_at=now_iso())


def activity_agent(state):
    req = state["request"]
    nights = nights_of(req)
    notes = []
    removed = [t.lower() for t in state.get("remove") or []]
    box = {"places": [a for a in state.get("activities") or [] if not any(t in a["name"].lower() for t in removed)],
           "center": state.get("center")}
    try:  # explicit user requests are always honoured first
        box["center"] = box["center"] or geocode(req["destination"])
        for name in state.get("add") or []:
            spot = geocode(f"{name}, {req['destination']}")
            if spot:
                box["places"].append(new_activity(name, spot))
            else:
                notes.append(f"Could not locate '{name}', so it was not added.")
    except Exception as exc:
        notes.append(f"Activity search problem: {exc}")

    def listing():
        """list_places(): show the current activities with duration and cost per person."""
        return "; ".join(f"{a['name']} ({a['interest']}, {a['hours']}h, {a['cost']:.0f} {CURRENCY})"
                         for a in box["places"]) or "no places yet"

    def suggest(count: int = 3, theme: str = ""):
        """suggest_places(count, theme): ask a local-expert model for new real places, geocoded and checked to
        be near the city. theme is optional (e.g. 'food' or 'free things')."""
        r = {**req, "interests": [theme] if theme else req["interests"]}
        try:
            fresh = suggest_activities(r, max(1, min(int(count), 6)), [a["name"] for a in box["places"]], box["center"])
        except Exception as exc:
            return f"Suggestion failed: {exc}"
        box["places"] += fresh
        return f"Added {len(fresh)}: " + ", ".join(a["name"] for a in fresh)

    def drop(keyword: str):
        """remove_place(keyword): delete activities whose name contains the keyword (to cut cost or travel time)."""
        before = len(box["places"])
        box["places"] = [a for a in box["places"] if keyword.lower() not in a["name"].lower()]
        return f"Removed {before - len(box['places'])}. Remaining: {listing()}"

    context = (
        f"Destination: {req['destination']}. Interests: {', '.join(req['interests']) or 'general sightseeing'}. "
        f"The trip has {nights} nights: aim for about {nights * 3} places (3 per night) and at least {nights}. "
        f"Per-person budget matters, so prefer a mix of free and cheap places.\n"
        f"Current places: {listing()}\n"
        f"Critic feedback: {(state.get('feedback') or {}).get('activity_agent', 'none')}"
    )
    goal = ("Curate the list of activities. Call list_places first, add places that match the interests until "
            "the target is met, and remove places if the critic says they are too costly or too far apart.")
    summary, used = run_agent("Activity Agent", goal,
                              {"list_places": listing, "suggest_places": suggest, "remove_place": drop}, context)
    if len(box["places"]) < nights:
        suggest(nights * 3 - len(box["places"]))  # safety net
        used.append("suggest_places(auto)")
    return finish(state, "activity_agent", summary + tools_note(used), activities=box["places"],
                  center=box["center"], target=nights * 3, add=[], remove=[],
                  notes=(state.get("notes") or []) + notes, activities_at=now_iso())


# ---------------------------------------------------------------- planner (deterministic specialist)

def planner_agent(state):
    result = budget_agent(state)
    result.update(route_agent({**state, **result}))
    selected = result.get("selected")
    if selected:
        summary = (f"built {len(result['packages'])} packages, selected #{selected['number']} ({selected['label']}); "
                   f"{result['conflicts']} conflicts, {len(result['unscheduled'])} unscheduled")
    else:
        summary = "could not build packages (flights or hotels missing)"
    return finish(state, "planner_agent", summary, **result)


# ---------------------------------------------------------------- critic agent

def critic_agent(state):
    """Reviews the finished plan with hard checks plus an LLM review, and sends work back to specialists."""
    req = state["request"]
    nights = nights_of(req)
    selected = state.get("selected")
    hard, facts = {}, {"budget": req["budget"], "nights": nights, "interests": req["interests"]}

    if not state.get("flights"):
        hard["flight_agent"] = f"No flights found ({state.get('flight_error') or 'empty result'}). Try a nearby airport city."
    if not state.get("hotels"):
        hard["hotel_agent"] = f"No hotels found ({state.get('hotel_error') or 'empty result'}). Try a nearby area."
    if selected:
        c = costs(state, selected["flight"], selected["hotel"])
        over = c["total"] - req["budget"]
        cheapest = min(costs(state, p["flight"], p["hotel"])["total"] for p in state["packages"])
        scheduled = sum(1 for d in state["days"] for i in d["items"] if i["type"] == "activity")
        facts.update({
            "total": c["total"], "over_budget_by": round(max(over, 0), 2), "cheapest_package_total": cheapest,
            "hotel": {"name": selected["hotel"]["name"], "rating": selected["hotel"]["rating"]},
            "flight": {"stops": selected["flight"]["stops"], "minutes": selected["flight"]["minutes"]},
            "days": [[i["name"] for i in d["items"] if i["type"] == "activity"] for d in state["days"]],
            "unscheduled": state.get("unscheduled"), "conflicts": state.get("conflicts"),
        })
        if over > 0:
            if c["activities"] > 0:
                hard["activity_agent"] = (f"Plan is {over:.0f} {CURRENCY} over budget: replace expensive "
                                          "activities with free or cheap ones.")
            if cheapest > req["budget"]:
                hard["flight_agent"] = "Even the cheapest package is over budget: look for cheaper flights or a nearby airport."
                hard["hotel_agent"] = "Even the cheapest package is over budget: look for cheaper hotels or a nearby area."
        if state.get("conflicts") or scheduled < nights:
            hard["activity_agent"] = (hard.get("activity_agent", "") + f" Only {scheduled} activities fit the schedule "
                                      f"for {nights} nights: choose places close to each other and to the hotel.").strip()

    soft = {}
    if selected and not hard:  # qualitative review only when the hard checks pass
        system = (
            "You are a strict travel plan reviewer. Check that activities match the interests, days are not "
            "overloaded, and the hotel and flight are reasonable for the price. Return ONLY JSON: "
            '{"approved": true|false, "issues": [{"agent": "flight_agent|hotel_agent|activity_agent", "instruction": "..."}]}. '
            "Only list real problems; if the plan is fine, approved is true and issues is empty."
        )
        try:
            out = ollama_json(system, json.dumps(facts))
            for item in out.get("issues") or []:
                if isinstance(item, dict) and item.get("agent") in RESEARCHERS and item.get("instruction"):
                    soft[item["agent"]] = str(item["instruction"])
        except Exception:
            pass
    issues = {**soft, **hard}

    revisions = state.get("revisions", 0)
    if not issues:
        return finish(state, "critic_agent", "approved the plan", critic="approved")
    summary = "; ".join(f"{agent}: {text}" for agent, text in issues.items())
    if revisions >= MAX_REVISIONS:
        notes = (state.get("notes") or []) + [f"Reviewer comment left unresolved ({agent}): {text}" for agent, text in issues.items()]
        return finish(state, "critic_agent", f"still sees issues after {revisions} revisions, sending to writer: {summary}",
                      critic="approved", notes=notes)
    status = {**(state.get("status") or {}), "planner_agent": "stale", **{agent: "stale" for agent in issues}}
    return {"critic": "pending", "revisions": revisions + 1, "feedback": issues, "status": status,
            "trace": (state.get("trace") or []) + [f"**critic_agent**: asked for revision {revisions + 1}/{MAX_REVISIONS} -> {summary}"]}


# ---------------------------------------------------------------- supervisor

def allowed_steps(state):
    """Which workers may legally run next, given what is done, stale or waiting for review."""
    status = state.get("status") or {}
    pending = [w for w in RESEARCHERS if status.get(w) != "done"]
    if pending:
        return pending
    if status.get("planner_agent") != "done":
        return ["planner_agent"]
    if state.get("critic") != "approved":
        return ["critic_agent"]
    return ["writer_agent"]


def supervisor_agent(state):
    steps = state.get("steps", 0) + 1
    options = allowed_steps(state)
    note = None
    if steps > MAX_STEPS:
        choice, note = "writer_agent", "step limit reached, wrapping up"
    elif len(options) == 1:
        choice = options[0]
    else:
        system = (
            "You are the supervisor of a team of travel-planning agents. Choose which specialist works next "
            'from the given options. Return ONLY JSON: {"next": "<agent name>", "reason": "<short reason>"}. '
            "Agents that have critic feedback waiting should go first. Flights are usually the slowest, so otherwise start there."
        )
        req = state["request"]
        user = (f"Options: {options}\nStatus: {json.dumps(state.get('status') or {})}\n"
                f"Critic feedback waiting: {json.dumps(state.get('feedback') or {})}\n"
                f"Trip: {req['origin']} -> {req['destination']}, budget {req['budget']} {CURRENCY}")
        try:
            out = ollama_json(system, user)
        except Exception:
            out = {}
        choice = out.get("next") if out.get("next") in options else options[0]
        note = str(out.get("reason") or "")[:120] or None
    update = {"next": choice, "steps": steps}
    if note:
        update["trace"] = (state.get("trace") or []) + [f"**supervisor**: routed to {choice} ({note})"]
    return update


# ---------------------------------------------------------------- writer

def writer_node(state):
    out = writer_agent(state)
    trace = state.get("trace") or []
    out["itinerary"] += "\n\n## How the agents built this plan\n" + "\n".join(f"- {line}" for line in trace)
    return out


graph = StateGraph(TravelState)
graph.add_node("intake", intake_agent)
graph.add_node("supervisor", supervisor_agent)
for name, agent in (("flight_agent", flight_agent), ("hotel_agent", hotel_agent), ("activity_agent", activity_agent),
                    ("planner_agent", planner_agent), ("critic_agent", critic_agent), ("writer_agent", writer_node)):
    graph.add_node(name, agent)
graph.set_entry_point("intake")
graph.add_conditional_edges("intake", lambda s: s["route"], {"end": END, "supervisor": "supervisor"})
graph.add_conditional_edges("supervisor", lambda s: s["next"], {w: w for w in WORKERS})
for worker in WORKERS[:-1]:
    graph.add_edge(worker, "supervisor")   # every worker reports back to the supervisor
graph.add_edge("writer_agent", END)
travel_graph = graph.compile()

LABELS = {"flight_agent": "✈️ Flight Agent", "hotel_agent": "🏨 Hotel Agent", "activity_agent": "🗺️ Activity Agent",
          "planner_agent": "📍 Planner", "critic_agent": "🔍 Critic", "writer_agent": "📝 Writer"}


GREETING = (
    "Hi! Describe your trip: where you leave from, destination, dates, number of travelers, "
    f"maximum budget in {CURRENCY} and your interests. Example: *Casablanca to Paris, 2026-12-15 to "
    "2026-12-19, 2 adults, budget 2500, culture and food.*"
)


def chat_turn(message, history, session):
    history = list(history or [])
    session = dict(session or {})
    if not message or not message.strip():
        yield history, session, "", gr.update(), gr.update()
        return
    history.append({"role": "user", "content": message})
    yield history, session, "", "⏳ Understanding your request…", gr.update()
    state = {**session, "message": message, "history": history[:-1]}
    produced = False
    try:
        for update in travel_graph.stream(state, config={"recursion_limit": 100}, stream_mode="updates"):
            for node, delta in update.items():
                state.update(delta)
                produced = produced or node == "writer_agent"
                if node == "supervisor":
                    text = f"🧭 Supervisor → {LABELS.get(delta['next'], delta['next'])} working…"
                elif node == "intake":
                    text = "🧠 Request understood."
                elif delta.get("trace"):
                    text = "✅ " + delta["trace"][-1].replace("**", "")[:160]
                else:
                    text = "⏳ Working…"
                yield history, session, "", text, gr.update()
    except Exception as exc:
        history.append({"role": "assistant", "content": f"❌ Something went wrong: {exc}"})
        yield history, session, "", "❌ Failed.", gr.update()
        return
    session = {k: v for k, v in state.items() if k not in ("message", "history")}
    history.append({"role": "assistant", "content": state.get("reply", "")})
    yield history, session, "", "✅ Done.", (state["itinerary"] if produced else gr.update())


def export_files(session):
    if not session or not session.get("itinerary"):
        return None
    with open("travel_itinerary.md", "w", encoding="utf-8") as file:
        file.write(session["itinerary"])
    keys = ("request", "selected", "packages", "days", "unscheduled", "conflicts", "flights",
            "hotels", "flights_at", "hotels_at", "activities", "activities_at")
    with open("travel_itinerary.json", "w", encoding="utf-8") as file:
        json.dump({k: session.get(k) for k in keys}, file, ensure_ascii=False, indent=2)
    return ["travel_itinerary.md", "travel_itinerary.json"]


def build_ui():
    with gr.Blocks(title="AI Travel Planner") as demo:
        gr.Markdown("# AI Travel Planner ✈️")
        session = gr.State({})
        try:
            chatbot = gr.Chatbot(value=[{"role": "assistant", "content": GREETING}], type="messages", height=350)
        except TypeError:
            chatbot = gr.Chatbot(value=[{"role": "assistant", "content": GREETING}], height=350)
        msg = gr.Textbox(label="Your message", placeholder="Describe your trip or ask for a change")
        send = gr.Button("Send", variant="primary")
        status = gr.Markdown()
        plan = gr.Markdown()
        io = dict(inputs=[msg, chatbot, session], outputs=[chatbot, session, msg, status, plan])
        send.click(chat_turn, **io)
        msg.submit(chat_turn, **io)
        export_button = gr.Button("Export itinerary")
        export_output = gr.File(label="Download", file_count="multiple")
        export_button.click(export_files, inputs=[session], outputs=[export_output])
    return demo


if __name__ == "__main__":
    if not RAPIDAPI_KEY:
        RAPIDAPI_KEY = getpass.getpass("RapidAPI key: ")
    build_ui().launch()

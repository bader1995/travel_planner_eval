"""REST API around travel_planner_multiagent.py (the original file is NOT modified).

Run:  uvicorn api:app --port 8000
Sessions live in memory (same idea as gr.State in the Gradio version): restarting the server clears them.
"""
import json
import sys
import threading
import time
import types
import uuid

import requests

try:
    import gradio  # noqa: F401
except ImportError:  # the agents never use gradio, only the old UI functions do
    sys.modules["gradio"] = types.ModuleType("gradio")

import travel_planner_multiagent as tp  # noqa: E402
import mock_provider  # noqa: E402

mock_provider.install()  # MOCK_API=auto|on|off, see mock_provider.py
from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import Response, StreamingResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

app = FastAPI(title="AI Travel Planner API")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


# ------------------------------------------------------------------ sessions

class Session:
    def __init__(self):
        self.id = uuid.uuid4().hex[:12]
        self.state = {}      # the graph state carried between turns (what gr.State held)
        self.history = []    # [{"role", "content"}]
        self.lock = threading.Lock()


SESSIONS = {}


def get_session(session_id):
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(404, "Unknown session. Create a new one with POST /api/sessions.")
    return session


class Message(BaseModel):
    message: str


# ------------------------------------------------------------------ structured plan payload

def plan_payload(state):
    """Turn the graph state into clean JSON for the frontend (and for your evaluation scripts)."""
    req = state.get("request")
    if not req:
        return None

    def money(flight, hotel):
        try:
            return tp.costs(state, flight, hotel)
        except Exception:
            return None

    packages = []
    for number, p in enumerate(state.get("packages") or [], 1):
        c = money(p["flight"], p["hotel"])
        packages.append({**p, "number": number, "costs": c,
                         "within_budget": bool(c and c["total"] <= req["budget"])})
    selected = state.get("selected")
    selected_costs = money(selected["flight"], selected["hotel"]) if selected else None
    days = [{"date": d["date"], "items": [{**i, "start_label": tp.hm(i["start"]), "end_label": tp.hm(i["end"])}
                                          for i in d["items"]]} for d in state.get("days") or []]
    mock_flights = any(f.get("mock") for f in state.get("flights") or [])
    mock_hotels = any(h.get("mock") for h in state.get("hotels") or [])
    sources = []
    for label, key in (("Flights: simulated dataset (local JSON)" if mock_flights else "Flights: Sky-Scrapper via RapidAPI", "flights_at"),
                       ("Hotels: simulated dataset (local JSON)" if mock_hotels else "Hotels: Booking.com via RapidAPI", "hotels_at"),
                       ("Activities: local LLM + OpenStreetMap Nominatim", "activities_at")):
        if state.get(key):
            sources.append({"name": label, "retrieved_at": state[key]})
    return {
        "request": req, "currency": tp.CURRENCY, "daily_spend": tp.DAILY_SPEND,
        "nights": tp.nights_of(req), "travelers": req["adults"] + req["children"],
        "flights": state.get("flights") or [], "hotels": state.get("hotels") or [],
        "flight_error": state.get("flight_error") or "", "hotel_error": state.get("hotel_error") or "",
        "packages": packages, "selected": selected, "selected_costs": selected_costs,
        "days": days, "unscheduled": state.get("unscheduled") or [], "conflicts": state.get("conflicts") or 0,
        "activities": state.get("activities") or [], "notes": state.get("notes") or [],
        "trace": state.get("trace") or [], "sources": sources,
        "mock_flights": mock_flights, "mock_hotels": mock_hotels,
        "markdown": state.get("itinerary") or "",
    }


# ------------------------------------------------------------------ running one turn

def progress_text(node, delta):
    if node == "supervisor":
        return f"Supervisor routed to {delta.get('next')}"
    if node == "intake":
        return "Request understood"
    if delta.get("trace"):
        return delta["trace"][-1].replace("**", "")[:200]
    return "Working"


def run_turn(session, message):
    """Generator of events: progress..., then done (or error)."""
    if not message or not message.strip():
        yield {"type": "error", "message": "Empty message."}
        return
    if not session.lock.acquire(blocking=False):
        yield {"type": "error", "message": "This session is still working on the previous message."}
        return
    started = time.time()
    try:
        state = {**session.state, "message": message, "history": list(session.history)}
        produced = False
        yield {"type": "progress", "node": "start", "text": "Understanding your request", "status": {}}
        for update in tp.travel_graph.stream(state, config={"recursion_limit": 100}, stream_mode="updates"):
            for node, delta in update.items():
                state.update(delta)
                produced = produced or node == "writer_agent"
                yield {"type": "progress", "node": node, "text": progress_text(node, delta),
                       "next": delta.get("next") if node == "supervisor" else None,
                       "status": state.get("status") or {}}
        session.state = {k: v for k, v in state.items() if k not in ("message", "history")}
        reply = state.get("reply", "")
        session.history += [{"role": "user", "content": message}, {"role": "assistant", "content": reply}]
        yield {"type": "done", "reply": reply, "produced": produced, "plan": plan_payload(session.state),
               "elapsed_s": round(time.time() - started, 1)}
    except Exception as exc:  # session state is left untouched, so the user can retry
        yield {"type": "error", "message": f"{type(exc).__name__}: {exc}"}
    finally:
        session.lock.release()


def sse(events):
    for event in events:
        yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


# ------------------------------------------------------------------ endpoints

@app.get("/api/eval")
def eval_results():
    import evaluation  # imported on demand, so the app still runs without deepeval
    return evaluation.load()


@app.post("/api/eval/run")
def eval_run(trials: int = Query(1, ge=1, le=10), judge: bool = True):
    import evaluation
    if not evaluation.start(trials, judge):
        raise HTTPException(409, "An evaluation is already running.")
    return {"started": True}

@app.get("/api/health")
def health():
    ollama = False
    try:
        ollama = requests.get(f"{tp.OLLAMA_URL}/api/tags", timeout=3).ok
    except requests.RequestException:
        pass
    return {"ollama": ollama, "model": tp.OLLAMA_MODEL, "rapidapi_key_set": bool(tp.RAPIDAPI_KEY), "mock_mode": mock_provider.MODE,
            "currency": tp.CURRENCY}


@app.post("/api/sessions")
def create_session():
    session = Session()
    SESSIONS[session.id] = session
    return {"session_id": session.id}


@app.get("/api/sessions/{session_id}")
def read_session(session_id: str):
    session = get_session(session_id)
    return {"session_id": session.id, "messages": session.history, "plan": plan_payload(session.state)
            if session.state.get("itinerary") else None}


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str):
    SESSIONS.pop(session_id, None)
    return {"deleted": True}


@app.post("/api/sessions/{session_id}/messages")
def post_message(session_id: str, body: Message):
    """Streams progress events (Server-Sent Events), then a final `done` event with the plan."""
    session = get_session(session_id)
    return StreamingResponse(sse(run_turn(session, body.message)), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/sessions/{session_id}/messages/sync")
def post_message_sync(session_id: str, body: Message):
    """Same as above without streaming: returns the final result. Handy for evaluation scripts."""
    session = get_session(session_id)
    last = None
    for last in run_turn(session, body.message):
        pass
    if not last or last["type"] == "error":
        raise HTTPException(500, (last or {}).get("message", "No result"))
    return last


@app.get("/api/sessions/{session_id}/export")
def export(session_id: str, format: str = Query("md", pattern="^(md|json)$")):
    session = get_session(session_id)
    if not session.state.get("itinerary"):
        raise HTTPException(404, "No itinerary to export yet.")
    if format == "md":
        body, media, name = session.state["itinerary"], "text/markdown", "travel_itinerary.md"
    else:
        body = json.dumps(plan_payload(session.state), ensure_ascii=False, indent=2, default=str)
        media, name = "application/json", "travel_itinerary.json"
    return Response(body, media_type=media + "; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})

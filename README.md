# Travel Planner: web version

```
backend/    FastAPI wrapper + your original travel_planner_multiagent.py (unchanged)
frontend/   React (Vite) interface
```

## Run it

Terminal 1 (backend)
```
cd backend
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # then put your RAPIDAPI_KEY inside
ollama serve                                          # if not already running
uvicorn api:app --port 8000
```
Do not use `--reload`: sessions live in memory and a reload erases them.

Terminal 2 (frontend)
```
cd frontend
npm install
npm run dev          # http://localhost:5173
```

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Ollama reachable? model, RapidAPI key set? |
| POST | `/api/sessions` | New conversation, returns `session_id` |
| GET | `/api/sessions/{id}` | Message history + current structured plan |
| DELETE | `/api/sessions/{id}` | End a session |
| POST | `/api/sessions/{id}/messages` | Send a message. Streams Server-Sent Events: `progress` ..., then `done` (reply + plan JSON) or `error` |
| POST | `/api/sessions/{id}/messages/sync` | Same, no streaming. Use this from evaluation scripts |
| GET | `/api/sessions/{id}/export?format=md\|json` | Download the itinerary |

Interactive docs: http://localhost:8000/docs

## Using it for the evaluation

`/messages/sync` returns the plan as JSON (request, packages, selected_costs, days with minutes,
conflicts, unscheduled, flights/hotels with prices and links, sources with retrieval timestamps).
Your metric functions can run directly on that JSON.

```python
import requests
B = "http://localhost:8000/api"
sid = requests.post(f"{B}/sessions").json()["session_id"]
r = requests.post(f"{B}/sessions/{sid}/messages/sync",
                  json={"message": "Casablanca to Paris, 2026-12-15 to 2026-12-19, 2 adults, budget 2500, culture"},
                  timeout=900).json()
plan = r["plan"]
print(plan["selected_costs"]["total"] <= plan["request"]["budget"], plan["conflicts"], r["elapsed_s"])
```

## Evaluation (DeepEval)
```
cd backend
pip install -r requirements-eval.txt
python evaluation.py 3        # 3 trials, or use the Evaluation button in the web app
```
Restart uvicorn after installing. The judge defaults to OLLAMA_MODEL; set JUDGE_MODEL for a different (ideally stronger) one.

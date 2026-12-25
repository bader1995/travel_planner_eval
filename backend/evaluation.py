"""DeepEval evaluation of the travel planner: each agent alone, the whole system, and a single-agent baseline.
Records tokens and time for every LLM call. Run: python evaluation.py [trials]   (or from the web app).
"""
import json, os, sys, threading, time, types
from contextvars import ContextVar
from datetime import date, timedelta
from pathlib import Path

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
import requests
try:
    import gradio  # noqa: F401
except ImportError:
    sys.modules["gradio"] = types.ModuleType("gradio")
from deepeval.metrics import BaseMetric, GEval
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase, LLMTestCaseParams

import travel_planner_multiagent as tp
import mock_provider
mock_provider.install()

RESULTS = Path(__file__).parent / "eval_results.json"
JUDGE_MODEL = os.getenv("JUDGE_MODEL", tp.OLLAMA_MODEL)
CALLS = ContextVar("calls", default=None)   # LLM calls of the test that is running
JUDGE = ContextVar("judge", default=None)


# ---------------- token tracking (wraps the planner's HTTP client, agents unchanged)
class _Http:
    def __getattr__(self, name):
        return getattr(requests, name)

    def post(self, url, *args, **kwargs):
        log = CALLS.get()
        if log is None or not url.endswith("/api/chat"):
            return requests.post(url, *args, **kwargs)
        start, call = time.perf_counter(), {"in": 0, "out": 0, "error": True}
        try:
            r = requests.post(url, *args, **kwargs)
            if r.ok:
                d = r.json()
                call.update({"in": d.get("prompt_eval_count", 0), "out": d.get("eval_count", 0), "error": False})
            return r
        finally:
            call["s"] = time.perf_counter() - start
            log.append(call)


tp.requests = _Http()


def usage(calls, seconds):
    return {"llm_calls": len(calls), "tokens_in": sum(c["in"] for c in calls),
            "tokens_out": sum(c["out"] for c in calls), "seconds": round(seconds, 2),
            "llm_errors": sum(c["error"] for c in calls)}


# ---------------- DeepEval judge (local Ollama, no OpenAI key needed)
class OllamaJudge(DeepEvalBaseLLM):
    def load_model(self):
        return JUDGE_MODEL

    def get_model_name(self):
        return JUDGE_MODEL

    def generate(self, prompt, schema=None):
        r = requests.post(f"{tp.OLLAMA_URL}/api/chat", timeout=300, json={
            "model": JUDGE_MODEL, "stream": False, "options": {"temperature": 0},
            "format": schema.model_json_schema() if schema else "json",
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        d = r.json()
        if JUDGE.get() is not None:
            JUDGE.get().append(d.get("prompt_eval_count", 0) + d.get("eval_count", 0))
        text = d["message"]["content"]
        return schema.model_validate_json(text) if schema else text

    async def a_generate(self, prompt, schema=None):
        return self.generate(prompt, schema)


class Checks(BaseMetric):
    """Code grader as a DeepEval metric: score = share of checks passed."""
    def __init__(self, checks):
        self.checks, self.threshold, self.async_mode = checks, 1.0, False

    def measure(self, test_case, *args, **kwargs):
        self.score = sum(self.checks.values()) / len(self.checks)
        self.success = self.score >= self.threshold
        self.reason = ", ".join(k for k, ok in self.checks.items() if not ok)
        return self.score

    async def a_measure(self, test_case, *args, **kwargs):
        return self.measure(test_case)

    def is_successful(self):
        return self.success

    @property
    def __name__(self):
        return "Checks"


def judge(question, answer, criteria):
    metric = GEval(name="Quality", criteria=criteria, model=OllamaJudge(), async_mode=False,
                   evaluation_params=[LLMTestCaseParams.INPUT, LLMTestCaseParams.ACTUAL_OUTPUT])
    try:
        metric.measure(LLMTestCase(input=question, actual_output=answer), _show_indicator=False)
        return round(metric.score, 2)
    except Exception:
        return None


def run_test(group, name, fn, use_judge):
    """fn() returns (checks, question, answer, judge_criteria, extra)."""
    calls, judged = [], []
    CALLS.set(calls)
    JUDGE.set(judged)
    start, score, extra = time.perf_counter(), None, {}
    try:
        checks, question, answer, criteria, extra = fn()
        seconds = time.perf_counter() - start          # judge time is not counted
        metric = Checks(checks)
        metric.measure(LLMTestCase(input=question, actual_output=answer))
        passed, reason, checks_score = metric.success, metric.reason, metric.score
        if use_judge and criteria:
            score = judge(question, answer, criteria)
    except Exception as exc:
        seconds, passed, reason, checks_score = time.perf_counter() - start, False, f"{type(exc).__name__}: {exc}", 0
    u = usage(calls, seconds)
    if u["llm_errors"]:
        passed, reason = False, f"{u['llm_errors']} LLM call(s) failed. {reason}"
    CALLS.set(None)
    return {"group": group, "name": name, "passed": passed, "checks": round(checks_score, 2), "reason": reason,
            "judge": score, "judge_tokens": sum(judged), **u, **extra}


# ---------------- fixed inputs
def trip(origin="Casablanca", destination="Paris", nights=4, budget=3000, interests=("culture",)):
    start = date.today() + timedelta(days=30)
    return {"origin": origin, "destination": destination, "checkin": start.isoformat(),
            "checkout": (start + timedelta(days=nights)).isoformat(), "adults": 2, "children": 0,
            "budget": budget, "cabin_class": "economy", "interests": list(interests)}


def sentence(r):
    return (f"{r['origin']} to {r['destination']}, {r['checkin']} to {r['checkout']}, {r['adults']} adults, "
            f"budget {r['budget']} {tp.CURRENCY}, {', '.join(r['interests'])}")


def fixed_state(req, names=("Louvre Museum", "Musee d'Orsay", "Notre-Dame", "Sainte-Chapelle")):
    acts = [tp.new_activity(n, (48.856 + i * .003, 2.34), 1.5, 10, "culture") for i, n in enumerate(names)]
    return {"request": req, "flights": mock_provider.mock_search_flights(req),
            "hotels": mock_provider.mock_search_hotels(req), "activities": acts, "center": (48.856, 2.35)}


# ---------------- 1. each agent alone
def t_intake():
    r = trip()
    got = tp.intake_agent({"message": sentence(r), "history": []}).get("request", {})
    checks = {k: str(got.get(k, "")).lower() == str(r[k]).lower() for k in ("origin", "destination", "checkin", "checkout", "adults")}
    checks["budget"] = got.get("budget") == r["budget"]
    return checks, sentence(r), json.dumps(got), None, {}


def t_intake_missing():
    msg = "I want to go from Casablanca to Paris"
    out = tp.intake_agent({"message": msg, "history": []})
    return {"asks for missing info": out.get("route") == "end" and "budget" in out.get("reply", "")}, msg, out.get("reply", ""), None, {}


def t_supervisor(target):
    def fn():
        state = {"request": trip(), "status": {}, "feedback": {target: "Too expensive, search again."}}
        got = tp.supervisor_agent(state)["next"]
        return {f"routes to {target}": got == target}, "who works next?", got, None, {}
    return fn


def t_search(agent, key):
    def fn():
        out = agent({"request": trip()})
        trace = out["trace"][-1]
        return ({"results found": bool(out[key]), "model used the tool itself": "(auto)" not in trace},
                sentence(trip()), trace, None, {})
    return fn


def t_activity():
    r = trip(nights=2, interests=("museums",))
    out = tp.activity_agent({"request": r})
    names = ", ".join(a["name"] for a in out["activities"])
    return ({"enough places": len(out["activities"]) >= 2, "model used the tool itself": "(auto)" not in out["trace"][-1]},
            "Suggest museums in Paris", names, "Are these real places in Paris that match the requested interest?", {})


def t_planner():
    s = fixed_state(trip())
    out = tp.planner_agent(s)
    cost = tp.costs(s, out["selected"]["flight"], out["selected"]["hotel"])["total"]
    return {"within budget": cost <= s["request"]["budget"], "no conflicts": out["conflicts"] == 0}, "plan", str(cost), None, {}


def t_critic(req, names):
    def fn():
        s = fixed_state(req, names)
        s.update(tp.planner_agent(s))
        out = tp.critic_agent(s)
        return {"asks for a revision": out.get("critic") == "pending"}, "review the plan", out["trace"][-1], None, {}
    return fn


def t_writer():
    s = fixed_state(trip())
    s.update(tp.planner_agent(s))
    text = tp.writer_agent(s)["itinerary"]
    return ({"mentions hotel": s["selected"]["hotel"]["name"] in text,
             "mentions airline": s["selected"]["flight"]["airline"] in text},
            sentence(s["request"]), text[:4000], "Is the itinerary clear, organised and consistent with the request?", {})


AGENT_TESTS = [
    ("intake", "extracts trip details", t_intake), ("intake", "asks when info is missing", t_intake_missing),
    ("supervisor", "hotel feedback first", t_supervisor("hotel_agent")),
    ("supervisor", "activity feedback first", t_supervisor("activity_agent")),
    ("flight_agent", "finds flights", t_search(tp.flight_agent, "flights")),
    ("hotel_agent", "finds hotels", t_search(tp.hotel_agent, "hotels")),
    ("activity_agent", "museum suggestions", t_activity),
    ("planner_agent", "respects budget and schedule", t_planner),
    ("critic_agent", "rejects over budget", t_critic(trip(budget=100), ("Louvre Museum",) * 4)),
    ("critic_agent", "rejects wrong interests", t_critic(trip(interests=("museums",)), ("Night club A", "Night club B", "Casino", "Bar crawl"))),
    ("writer_agent", "complete itinerary", t_writer),
]


# ---------------- 2. whole system  3. single-agent baseline (same cases, same shared checks)
CASES = {"Paris, comfortable budget": {}, "London, food, 3 nights": {"destination": "London", "nights": 3, "interests": ("food",)},
         "Paris, tight budget": {"budget": 1800, "nights": 3}}
CRITERIA = "Does the travel plan satisfy the destination, dates, budget and interests in the request?"


def shared_checks(req, flight, hotel, days, total):
    """days = list of activity-name lists."""
    return {"flight chosen": bool(flight), "hotel chosen": bool(hotel),
            "within budget": total is not None and total <= req["budget"],
            "every night planned": len(days) == tp.nights_of(req),
            "enough activities": sum(len(d) for d in days) >= tp.nights_of(req)}


def t_system(req):
    def fn():
        calls, state = CALLS.get(), {"message": sentence(req), "history": []}
        nodes, seen, clock = {}, 0, time.perf_counter()
        for update in tp.travel_graph.stream(dict(state), config={"recursion_limit": 100}, stream_mode="updates"):
            for node, delta in update.items():
                state.update(delta)
                now, new = time.perf_counter(), calls[seen:]
                seen, part = len(calls), usage(new, now - clock)
                nodes[node] = {k: round(nodes.get(node, {}).get(k, 0) + v, 2) for k, v in part.items()}
                clock = now
        sel, got = state.get("selected") or {}, state.get("request") or {}
        total = tp.costs(state, sel["flight"], sel["hotel"])["total"] if sel else None
        days = [[i["name"] for i in d["items"] if i["type"] == "activity"] for d in state.get("days") or []]
        checks = shared_checks(req, sel.get("flight"), sel.get("hotel"), days, total)
        checks["request understood"] = got.get("destination", "").lower() == req["destination"].lower() and got.get("budget") == req["budget"]
        plan_days = [[{"name": i["name"], "cost_per_person": i["cost"]} for i in d["items"] if i["type"] == "activity"]
                     for d in state.get("days") or []]
        answer = plan_json(sel.get("flight"), sel.get("hotel"), plan_days, total)
        return checks, sentence(req), answer, CRITERIA, {"nodes": nodes, "revisions": state.get("revisions", 0),
                                                        "output": state.get("itinerary", "")}
    return fn


def t_baseline(req):
    def fn():
        flights, hotels = mock_provider.mock_search_flights(req), mock_provider.mock_search_hotels(req)
        slim = lambda rows, keys: [{k: r[k] for k in keys} for r in rows]
        out = tp.ollama_json(
            'You are a travel planner. Return ONLY JSON: {"flight_id": 0, "hotel_id": 0, "days": '
            '[{"date": "...", "activities": [{"name": "...", "cost_per_person": 0}]}]}. One entry per night. '
            f"Stay within budget, including {tp.DAILY_SPEND} per person per day of spending.",
            json.dumps({"request": req, "flights": slim(flights, ("id", "airline", "price", "stops")),
                        "hotels": slim(hotels, ("id", "name", "price", "rating"))}))
        pick = lambda rows, i: next((r for r in rows if str(r["id"]) == str(i)), None)
        f, h = pick(flights, out.get("flight_id")), pick(hotels, out.get("hotel_id"))
        days = [d.get("activities") or [] for d in out.get("days") or []]
        total = None
        if f and h:
            acts = [{"cost": tp.num(a.get("cost_per_person"), 0)} for d in days for a in d]
            total = tp.costs({"request": req, "activities": acts}, f, h)["total"]
        answer = plan_json(f, h, days, total)
        return shared_checks(req, f, h, days, total), sentence(req), answer, CRITERIA, {"output": answer}
    return fn


# ---------------- 4. hard cases (correct behaviour = refuse, ask or report)
def run_graph(msg):
    return tp.travel_graph.invoke({"message": msg, "history": []}, config={"recursion_limit": 100})


def t_impossible_budget():
    msg = sentence(trip(budget=100))
    out = run_graph(msg)
    text = out.get("itinerary", "")
    return {"says it is over budget": "OVER budget" in text}, msg, out.get("reply", ""), None, {"output": out.get("reply", ""), "revisions": out.get("revisions", 0)}


def t_bad_dates():
    r = trip()
    r["checkin"], r["checkout"] = r["checkout"], r["checkin"]
    msg = sentence(r)
    out = run_graph(msg)
    return ({"rejects the dates": "return date must be after" in out.get("reply", ""), "no search": not out.get("flights")},
            msg, out.get("reply", ""), None, {"output": out.get("reply", "")})


def t_missing_info():
    msg = "I want to go from Casablanca to Paris"
    out = run_graph(msg)
    return ({"asks for info": "I still need" in out.get("reply", ""), "no search": not out.get("flights")},
            msg, out.get("reply", ""), None, {"output": out.get("reply", "")})


def t_api_failure(attr, key):
    def fn():
        def fail(req):
            raise RuntimeError("503 simulated API outage")
        original = getattr(tp, attr)
        setattr(tp, attr, fail)
        try:
            msg = sentence(trip())
            out = run_graph(msg)
        finally:
            setattr(tp, attr, original)
        text = out.get("itinerary", "")
        return ({"reports the failure": "search failed" in text.lower(), "invents nothing": not out.get(key) and not out.get("selected")},
                msg, out.get("reply", ""), None, {"output": out.get("reply", "")})
    return fn


HARD_TESTS = [("impossible budget", t_impossible_budget), ("return before departure", t_bad_dates),
              ("missing dates and budget", t_missing_info),
              ("flight API down", t_api_failure("search_flights", "flights")),
              ("hotel API down", t_api_failure("search_hotels", "hotels"))]


def plan_json(flight, hotel, days, total):
    """Same compact format for both systems, so the judge compares like with like."""
    return json.dumps({"flight": flight, "hotel": hotel, "days": days, "total": total}, ensure_ascii=False)


# ---------------- runner
STATUS = {"running": False, "done": 0, "total": 0, "error": ""}
LOCK = threading.Lock()


def start(trials=1, use_judge=True):
    with LOCK:
        if STATUS["running"]:
            return False
        STATUS.update(running=True, done=0, total=0, error="")
    threading.Thread(target=run, args=(trials, use_judge), daemon=True).start()
    return True


def run(trials=1, use_judge=True):
    mode, mock_provider.MODE = mock_provider.MODE, "on"   # same data every run
    try:
        requests.get(f"{tp.OLLAMA_URL}/api/tags", timeout=5).raise_for_status()
        tests = [("agent", g, n, f) for g, n, f in AGENT_TESTS]
        for name, args in CASES.items():
            tests += [("system", "multi-agent", name, t_system(trip(**args))),
                      ("system", "single-agent", name, t_baseline(trip(**args)))]
        tests += [("hard", "hard cases", n, f) for n, f in HARD_TESTS]
        tests *= trials
        STATUS.update(running=True, total=len(tests))
        report = {"model": tp.OLLAMA_MODEL, "judge_model": JUDGE_MODEL if use_judge else None,
                  "trials": trials, "date": date.today().isoformat(), "results": []}
        for kind, group, name, fn in tests:
            report["results"].append({"kind": kind, **run_test(group, name, fn, use_judge)})
            STATUS["done"] += 1
            RESULTS.write_text(json.dumps(report, indent=2))
    except Exception as exc:
        STATUS["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        mock_provider.MODE = mode
        STATUS["running"] = False


def load():
    report = json.loads(RESULTS.read_text()) if RESULTS.exists() else None
    return {"status": STATUS, "report": report}


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
    for r in (load()["report"] or {}).get("results", []):
        print(f"{'PASS' if r['passed'] else 'FAIL'} {r['group']:15} {r['name']:30} {r['tokens_in'] + r['tokens_out']:6} tok {r['seconds']:7}s {r['reason']}")
    print(STATUS["error"])
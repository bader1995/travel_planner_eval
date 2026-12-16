import { useCallback, useEffect, useState } from "react";
import { createSession, deleteSession, getHealth, getSession, sendMessage } from "./api";
import Chat from "./components/Chat.jsx";
import Plan from "./components/Plan.jsx";
import Evaluation from "./components/Evaluation.jsx";
import "./styles.css";

const STORAGE_KEY = "travel_planner_session";
const WORKERS = ["flight_agent", "hotel_agent", "activity_agent", "planner_agent", "critic_agent", "writer_agent"];

export default function App() {
  const [sessionId, setSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [plan, setPlan] = useState(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(null);
  const [health, setHealth] = useState(null);
  const [showEval, setShowEval] = useState(false);
  const [pane, setPane] = useState("chat"); // only used on narrow screens

  const startSession = useCallback(async () => {
    const { session_id } = await createSession();
    localStorage.setItem(STORAGE_KEY, session_id);
    setSessionId(session_id);
    setMessages([]);
    setPlan(null);
    setPane("chat");
  }, []);

  useEffect(() => {
    getHealth().then(setHealth).catch(() => setHealth({ offline: true }));
    const saved = localStorage.getItem(STORAGE_KEY);
    (async () => {
      if (saved) {
        try {
          const data = await getSession(saved);
          setSessionId(saved);
          setMessages(data.messages);
          setPlan(data.plan);
          return;
        } catch { /* the server restarted: fall through and open a new session */ }
      }
      await startSession().catch(() => setHealth({ offline: true }));
    })();
  }, [startSession]);

  const send = useCallback(async (text) => {
    const message = text.trim();
    if (!message || busy || !sessionId) return;
    setMessages((m) => [...m, { role: "user", content: message }]);
    setBusy(true);
    setProgress({ text: "Understanding your request", status: {}, active: null, finished: [] });
    const onEvent = (event) => {
      if (event.type === "progress") {
        setProgress((p) => ({
          text: event.text,
          status: event.status || p.status,
          active: event.node === "supervisor" ? event.next : WORKERS.includes(event.node) ? null : p.active,
          finished: event.node === "writer_agent" ? [...p.finished, "writer_agent"] : p.finished,
        }));
      } else if (event.type === "done") {
        setMessages((m) => [...m, { role: "assistant", content: event.reply }]);
        if (event.produced && event.plan) {
          setPlan(event.plan);
          setPane("plan");
        }
      } else if (event.type === "error") {
        setMessages((m) => [...m, { role: "assistant", content: event.message, error: true }]);
      }
    };
    try {
      await sendMessage(sessionId, message, onEvent);
    } catch (error) {
      setMessages((m) => [...m, { role: "assistant", content: `Could not reach the server: ${error.message}`, error: true }]);
    } finally {
      setBusy(false);
      setProgress(null);
    }
  }, [busy, sessionId]);

  const newTrip = async () => {
    if (sessionId) deleteSession(sessionId).catch(() => {});
    await startSession();
  };

  const problem = health?.offline
    ? "The API is not reachable. Start the backend: uvicorn api:app --port 8000"
    : health && !health.ollama
    ? `Ollama is not responding. Start it and pull the model: ollama pull ${health.model}`
    : health && !health.rapidapi_key_set
    ? "RAPIDAPI_KEY is missing in backend/.env, so flight and hotel searches will fail."
    : "";

  return (
    <div className="app">
      <header className="topbar">
        <h1>Travel Planner</h1>
        <nav className="pane-switch" aria-label="Switch panel">
          <button className={pane === "chat" ? "on" : ""} onClick={() => setPane("chat")}>Chat</button>
          <button className={pane === "plan" ? "on" : ""} onClick={() => setPane("plan")} disabled={!plan}>Plan</button>
        </nav>
        <button className="ghost" onClick={() => setShowEval((v) => !v)}>{showEval ? "Back to planner" : "Evaluation"}</button>
        <button className="ghost" onClick={newTrip} disabled={busy}>New trip</button>
      </header>
      {problem && <div className="banner" role="alert">{problem}</div>}
      {showEval ? <Evaluation /> : <main className={`panes show-${pane}`}>
        <Chat messages={messages} busy={busy} progress={progress} hasPlan={!!plan} onSend={send} ready={!!sessionId} />
        <Plan plan={plan} sessionId={sessionId} busy={busy} onAsk={send} />
      </main>}
    </div>
  );
}

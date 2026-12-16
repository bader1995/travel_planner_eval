import { useEffect, useRef, useState } from "react";

const AGENTS = [
  ["flight_agent", "Flights"],
  ["hotel_agent", "Hotels"],
  ["activity_agent", "Activities"],
  ["planner_agent", "Planner"],
  ["critic_agent", "Critic"],
  ["writer_agent", "Writer"],
];

const EXAMPLES = [
  "Casablanca to Paris, 2026-12-15 to 2026-12-19, 2 adults, budget 2500, culture and food",
  "Madrid to Rome, 2027-02-10 to 2027-02-14, 1 adult, budget 1200, history and walking",
];

const FOLLOW_UPS = ["Why this package?", "Choose package 2", "Remove museums", "Add the Eiffel Tower"];

function AgentTrack({ progress }) {
  const stateOf = (id) => {
    if (progress.active === id) return "active";
    if (id === "writer_agent") return progress.finished.includes(id) ? "done" : "idle";
    const status = progress.status[id];
    return status === "done" ? "done" : status === "stale" ? "revising" : "idle";
  };
  return (
    <div className="track" aria-live="polite">
      <ul>
        {AGENTS.map(([id, label]) => (
          <li key={id} className={stateOf(id)}>{label}</li>
        ))}
      </ul>
      <p>{progress.text}</p>
    </div>
  );
}

export default function Chat({ messages, busy, progress, hasPlan, onSend, ready }) {
  const [draft, setDraft] = useState("");
  const endRef = useRef(null);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, progress]);

  const submit = () => {
    if (!draft.trim()) return;
    onSend(draft);
    setDraft("");
  };

  return (
    <section className="chat" aria-label="Conversation">
      <div className="messages">
        {messages.length === 0 && (
          <div className="empty">
            <h2>Where to next?</h2>
            <p>Tell me where you leave from, where you go, the dates, who travels, your maximum budget and what you enjoy.</p>
            {EXAMPLES.map((text) => (
              <button key={text} className="example" onClick={() => setDraft(text)}>{text}</button>
            ))}
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`bubble ${m.role}${m.error ? " error" : ""}`}>{m.content}</div>
        ))}
        {busy && progress && <AgentTrack progress={progress} />}
        <div ref={endRef} />
      </div>
      {hasPlan && !busy && (
        <div className="chips">
          {FOLLOW_UPS.map((text) => (
            <button key={text} onClick={() => onSend(text)}>{text}</button>
          ))}
        </div>
      )}
      <div className="composer">
        <textarea
          value={draft}
          rows={2}
          placeholder={hasPlan ? "Ask a question or change the plan" : "Describe your trip"}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
          }}
          disabled={!ready}
        />
        <button className="primary" onClick={submit} disabled={busy || !draft.trim() || !ready}>
          {busy ? "Working" : "Send"}
        </button>
      </div>
    </section>
  );
}

import { useEffect, useState } from "react";
import { getEval, runEval } from "../api";

const avg = (rows, f) => (rows.length ? rows.reduce((s, r) => s + f(r), 0) / rows.length : 0);
const tokens = (r) => r.tokens_in + r.tokens_out;

function summarize(rows, key) {
  const groups = {};
  rows.forEach((r) => (groups[r[key]] ||= []).push(r));
  return Object.entries(groups).map(([name, g]) => {
    const judged = g.filter((r) => r.judge != null);
    return { name, runs: g.length, success: 100 * avg(g, (r) => +r.passed), tokens: avg(g, tokens),
             seconds: avg(g, (r) => r.seconds), calls: avg(g, (r) => r.llm_calls),
             judge: judged.length ? avg(judged, (r) => r.judge).toFixed(2) : "-" };
  });
}

function Table({ title, head, rows }) {
  return (
    <section>
      <h3>{title}</h3>
      <div className="eval-scroll">
        <table className="eval-table">
          <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </section>
  );
}

const bar = (value) => (<span><span className="eval-bar"><i style={{ width: `${value}%` }} /></span> {value.toFixed(0)}%</span>);
const HEAD = ["Name", "Runs", "Success", "Avg tokens", "Avg time (s)", "Avg LLM calls", "Judge (0-1)"];
const line = (s) => [s.name, s.runs, bar(s.success), Math.round(s.tokens), s.seconds.toFixed(1), s.calls.toFixed(1), s.judge];

export default function Evaluation() {
  const [data, setData] = useState(null);
  const [trials, setTrials] = useState(1);
  const [judge, setJudge] = useState(true);
  const [error, setError] = useState("");

  const refresh = () => getEval().then((d) => { setData(d); setError(""); }).catch((e) => setError(e.message));
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  }, []);

  const status = data?.status;
  const rows = data?.report?.results || [];
  const system = rows.filter((r) => r.kind === "system");
  const nodes = {};
  system.filter((r) => r.nodes).forEach((r) =>
    Object.entries(r.nodes).forEach(([n, v]) => (nodes[n] ||= []).push(v)));
  const runs = system.filter((r) => r.nodes).length;

  return (
    <div className="eval">
      <div className="eval-controls">
        <label>Trials <input type="number" min="1" max="10" value={trials} onChange={(e) => setTrials(+e.target.value || 1)} /></label>
        <label><input type="checkbox" checked={judge} onChange={(e) => setJudge(e.target.checked)} /> LLM judge</label>
        <button className="ghost" disabled={status?.running} onClick={() => runEval(trials, judge).then(refresh).catch((e) => setError(e.message))}>
          {status?.running ? `Running ${status.done}/${status.total}` : "Run evaluation"}
        </button>
      </div>
      {(error || status?.error) && <p className="over">{error || status.error}</p>}
      {!rows.length ? <p className="muted">No results yet.</p> : (
        <>
          <p className="muted">Model {data.report.model}, {data.report.date}, {data.report.trials} trial(s). Simulated flight and hotel data.</p>
          <Table title="Multi-agent vs single agent" head={HEAD} rows={summarize(system, "group").map(line)} />
          <Table title="Each agent alone" head={HEAD} rows={summarize(rows.filter((r) => r.kind === "agent"), "group").map(line)} />
          <Table title="Where tokens and time go (full system, average per request)" head={["Agent", "Tokens in", "Tokens out", "Time (s)", "LLM calls"]}
            rows={Object.entries(nodes).map(([n, v]) => [n, ...["tokens_in", "tokens_out", "seconds", "llm_calls"].map((k) => +(v.reduce((s, x) => s + x[k], 0) / runs).toFixed(1))])} />
          <Table title="Every test run" head={["Group", "Test", "Result", "Tokens", "Time (s)", "Judge", "Why it failed"]}
            rows={rows.map((r) => [r.group, r.name, <b className={r.passed ? "ok" : "over"}>{r.passed ? "Pass" : "Fail"}</b>, tokens(r), r.seconds, r.judge ?? "-", r.reason])} />
        </>
      )}
    </div>
  );
}

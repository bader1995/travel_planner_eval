import { useMemo, useState } from "react";
import { exportUrl } from "../api";
import { fmtDateTime, fmtDay, fmtDuration, makeMoney } from "../format";

const TABS = [["itinerary", "Itinerary"], ["options", "Flights and hotels"], ["sources", "Sources and checks"]];

function BudgetBar({ costs, budget, money }) {
  const parts = [
    ["Flights", costs.flights, "var(--c-flight)"],
    ["Hotel", costs.hotel, "var(--c-hotel)"],
    ["Activities", costs.activities, "var(--c-activity)"],
    ["Meals and transport", costs.daily, "var(--c-daily)"],
  ];
  const scale = Math.max(costs.total, budget) * 1.04;
  const gap = budget - costs.total;
  return (
    <div className="budget">
      <div className="budget-head">
        <strong>{money(costs.total)}</strong>
        <span>of {money(budget)} maximum</span>
        <em className={gap >= 0 ? "ok" : "over"}>
          {gap >= 0 ? `${money(gap)} under budget` : `Over budget by ${money(-gap)}`}
        </em>
      </div>
      <div className="bar" role="img" aria-label={`Total ${money(costs.total)} against a budget of ${money(budget)}`}>
        {parts.map(([label, value, color]) => (
          <span key={label} style={{ width: `${(value / scale) * 100}%`, background: color }} title={`${label}: ${money(value)}`} />
        ))}
        <i className="limit" style={{ left: `${(budget / scale) * 100}%` }} title="Budget limit" />
      </div>
      <ul className="legend">
        {parts.map(([label, value, color]) => (
          <li key={label}><b style={{ background: color }} />{label} {money(value)}</li>
        ))}
      </ul>
    </div>
  );
}

function Packages({ plan, money, onAsk, busy }) {
  return (
    <div className="packages">
      {plan.packages.map((p) => {
        const chosen = plan.selected?.number === p.number;
        return (
          <article key={p.number} className={`package${chosen ? " chosen" : ""}`}>
            <h4>{p.label}</h4>
            <p>{p.flight.airline}, {p.flight.stops === 0 ? "direct" : `${p.flight.stops} stop${p.flight.stops > 1 ? "s" : ""}`}, {fmtDuration(p.flight.minutes)}</p>
            <p>{p.hotel.name}{p.hotel.rating ? ` (${p.hotel.rating})` : ""}</p>
            <div className="package-foot">
              <strong>{money(p.costs?.total)}</strong>
              <span className={p.within_budget ? "ok" : "over"}>{p.within_budget ? "within budget" : "over budget"}</span>
            </div>
            {chosen ? <span className="tag">In your plan</span>
              : <button className="ghost small" disabled={busy} onClick={() => onAsk(`Choose package ${p.number}`)}>Use this package</button>}
          </article>
        );
      })}
    </div>
  );
}

function Timeline({ days }) {
  return (
    <div className="days">
      {days.map((day, index) => (
        <section key={day.date} className="day">
          <h4><span>Day {index + 1}</span> {fmtDay(day.date)}</h4>
          {day.items.length === 0 && <p className="muted">Free day</p>}
          <ol>
            {day.items.map((item, i) => (
              <li key={i} className={item.type}>
                {item.type === "activity" && item.travel > 0 && (
                  <div className="leg">{item.travel} min, {item.km} km from the previous stop</div>
                )}
                <div className="stop">
                  <time>{item.start_label}<small>{item.end_label}</small></time>
                  <div>
                    <strong>{item.name}</strong>
                    {item.type === "activity" && (
                      <span>{item.interest}{item.cost > 0 ? `, about ${item.cost.toFixed(0)} per person` : ", free"}</span>
                    )}
                  </div>
                </div>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}

function Itinerary({ plan, money, onAsk, busy }) {
  const { request: r } = plan;
  return (
    <>
      <div className="summary">
        <h2>{r.origin} to {r.destination}</h2>
        <p>
          {fmtDay(r.checkin)} to {fmtDay(r.checkout)}, {plan.nights} nights, {plan.travelers} traveler{plan.travelers > 1 ? "s" : ""}
          {r.interests.length ? `, ${r.interests.join(", ")}` : ""}
        </p>
      </div>
      {plan.selected_costs && <BudgetBar costs={plan.selected_costs} budget={r.budget} money={money} />}
      {plan.packages.length > 0 && (
        <>
          <h3>Packages</h3>
          <Packages plan={plan} money={money} onAsk={onAsk} busy={busy} />
        </>
      )}
      <h3>Day by day</h3>
      {plan.days.length ? <Timeline days={plan.days} /> : <p className="muted">No itinerary yet: flights or hotels are missing.</p>}
      {plan.unscheduled.length > 0 && (
        <p className="notice">Not scheduled and not counted in the budget: {plan.unscheduled.join(", ")}</p>
      )}
    </>
  );
}

function Options({ plan, money }) {
  const chosenFlight = plan.selected?.flight.id;
  const chosenHotel = plan.selected?.hotel.id;
  return (
    <>
      <h3>Flights</h3>
      {plan.flight_error && <p className="notice">Flight search failed: {plan.flight_error}</p>}
      <div className="table-wrap">
        <table>
          <thead><tr><th>Airline</th><th>Price</th><th>Outbound</th><th>Return</th><th>Duration</th><th>Stops</th><th /></tr></thead>
          <tbody>
            {plan.flights.map((f) => (
              <tr key={f.id} className={f.id === chosenFlight ? "chosen" : ""}>
                <td>{f.airline}</td>
                <td>{money(f.price)}</td>
                <td>{fmtDateTime(f.out_departure)}</td>
                <td>{fmtDateTime(f.ret_departure)}</td>
                <td>{fmtDuration(f.minutes)}</td>
                <td>{f.stops}</td>
                <td><a href={f.link} target="_blank" rel="noreferrer">Open</a></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">Prices for all travelers, round trip. Retrieved {fmtDateTime(plan.sources.find((s) => s.name.startsWith("Flights"))?.retrieved_at)}.</p>
      <h3>Hotels</h3>
      {plan.hotel_error && <p className="notice">Hotel search failed: {plan.hotel_error}</p>}
      <div className="table-wrap">
        <table>
          <thead><tr><th>Hotel</th><th>Rating</th><th>Stay price</th><th /></tr></thead>
          <tbody>
            {plan.hotels.map((h) => (
              <tr key={h.id} className={h.id === chosenHotel ? "chosen" : ""}>
                <td>{h.name}</td>
                <td>{h.rating || "n/a"}</td>
                <td>{money(h.price)}</td>
                <td><a href={h.link} target="_blank" rel="noreferrer">Open</a></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">Total for {plan.nights} nights. Retrieved {fmtDateTime(plan.sources.find((s) => s.name.startsWith("Hotels"))?.retrieved_at)}.</p>
    </>
  );
}

function Sources({ plan, sessionId }) {
  const agentLog = useMemo(() => plan.trace.map((line) => {
    const match = line.match(/^\*\*(.+?)\*\*:\s*(.*)$/);
    return match ? [match[1], match[2]] : ["", line];
  }), [plan.trace]);
  return (
    <>
      <h3>Checks</h3>
      <ul className="checks">
        <li className={plan.conflicts === 0 ? "ok" : "over"}>Schedule conflicts: {plan.conflicts}</li>
        <li className={plan.unscheduled.length === 0 ? "ok" : "warn"}>Activities left out: {plan.unscheduled.length}</li>
        {plan.selected_costs && (
          <li className={plan.selected_costs.total <= plan.request.budget ? "ok" : "over"}>
            Total {plan.selected_costs.total.toFixed(2)} against {plan.request.budget.toFixed(2)} {plan.currency}
          </li>
        )}
      </ul>
      <h3>Where the data comes from</h3>
      <ul className="sources">
        {plan.sources.map((s) => (
          <li key={s.name}><strong>{s.name}</strong><span>retrieved {fmtDateTime(s.retrieved_at)}</span></li>
        ))}
      </ul>
      <p className="muted">
        Flight and hotel prices are search snapshots, not bookings. Activity costs are rough estimates and opening
        hours are not verified. Distances are straight lines, at {20} km/h plus 5 minutes per stop.
      </p>
      {plan.notes.length > 0 && <ul className="notes">{plan.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>}
      <h3>What the agents did</h3>
      <ul className="trace">
        {agentLog.map(([who, what], i) => <li key={i}><b>{who}</b> {what}</li>)}
      </ul>
      <h3>Export</h3>
      <div className="export">
        <a className="btn" href={exportUrl(sessionId, "md")}>Markdown</a>
        <a className="btn" href={exportUrl(sessionId, "json")}>JSON</a>
        <button className="btn" onClick={() => window.print()}>Print or save as PDF</button>
      </div>
    </>
  );
}

export default function Plan({ plan, sessionId, busy, onAsk }) {
  const [tab, setTab] = useState("itinerary");
  const money = useMemo(() => makeMoney(plan?.currency || "USD"), [plan?.currency]);

  if (!plan) {
    return (
      <section className="plan empty-plan" aria-label="Trip plan">
        <p>Your itinerary will appear here once the agents have searched flights and hotels and scheduled the days.</p>
      </section>
    );
  }
  return (
    <section className="plan" aria-label="Trip plan">
      <div className="tabs" role="tablist">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>{label}</button>
        ))}
      </div>
      <div className="plan-body">
        {tab === "itinerary" && <Itinerary plan={plan} money={money} onAsk={onAsk} busy={busy} />}
        {tab === "options" && <Options plan={plan} money={money} />}
        {tab === "sources" && <Sources plan={plan} sessionId={sessionId} />}
      </div>
    </section>
  );
}

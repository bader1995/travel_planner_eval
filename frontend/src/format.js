export function makeMoney(currency) {
  try {
    const f = new Intl.NumberFormat("en", { style: "currency", currency, maximumFractionDigits: 0 });
    return (n) => (n == null ? "n/a" : f.format(n));
  } catch {
    return (n) => (n == null ? "n/a" : `${Math.round(n)} ${currency}`);
  }
}
export const fmtDay = (iso) =>
  new Date(iso + "T12:00:00").toLocaleDateString("en", { weekday: "short", day: "numeric", month: "short" });
export const fmtDateTime = (iso) =>
  iso ? new Date(iso).toLocaleString("en", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "n/a";
export const fmtDuration = (m) => `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}`;

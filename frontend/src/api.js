const BASE = import.meta.env.VITE_API_URL || "";

async function json(response) {
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail || detail; } catch { /* keep statusText */ }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

export const getHealth = () => fetch(`${BASE}/api/health`).then(json);
export const createSession = () => fetch(`${BASE}/api/sessions`, { method: "POST" }).then(json);
export const getSession = (id) => fetch(`${BASE}/api/sessions/${id}`).then(json);
export const deleteSession = (id) => fetch(`${BASE}/api/sessions/${id}`, { method: "DELETE" });
export const exportUrl = (id, format) => `${BASE}/api/sessions/${id}/export?format=${format}`;

export const getEval = () => fetch(`${BASE}/api/eval`).then(json);
export const runEval = (trials, judge) => fetch(`${BASE}/api/eval/run?trials=${trials}&judge=${judge}`, { method: "POST" }).then(json);

/** POST a message and call onEvent for every Server-Sent Event (progress..., done | error). */
export async function sendMessage(id, message, onEvent) {
  const response = await fetch(`${BASE}/api/sessions/${id}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
  });
  if (!response.ok) await json(response);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop();
    for (const part of parts) {
      const line = part.split("\n").find((l) => l.startsWith("data: "));
      if (line) onEvent(JSON.parse(line.slice(6)));
    }
  }
}

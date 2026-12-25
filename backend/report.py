"""Summary tables from eval_results.json. Run: python report.py"""
import json, math
from statistics import mean, stdev

report = json.load(open("eval_results.json"))
rows = report["results"]


def wilson(k, n, z=1.96):
    p, d = k / n, 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f"{max(0, c - h):.0%}-{min(1, c + h):.0%}"


def spread(values):
    return f"{mean(values):.1f} ± {stdev(values) if len(values) > 1 else 0:.1f}" if values else "-"


def table(title, key):
    print(f"\n## {title}\n| Name | n | Success | 95% CI | Tokens | Time (s) | LLM calls | Judge |\n|---|---|---|---|---|---|---|---|")
    groups = {}
    for r in rows:
        if name := key(r):
            groups.setdefault(name, []).append(r)
    for name, g in groups.items():
        n, k = len(g), sum(r["passed"] for r in g)
        print(f"| {name} | {n} | {k / n:.0%} | {wilson(k, n)} | {spread([r['tokens_in'] + r['tokens_out'] for r in g])} | "
              f"{spread([r['seconds'] for r in g])} | {spread([r['llm_calls'] for r in g])} | "
              f"{spread([r['judge'] for r in g if r['judge'] is not None])} |")


print(f"Model {report['model']}, {report['trials']} trials, {report['date']}, mock flight/hotel data")
table("Each agent alone", lambda r: r["group"] if r["kind"] == "agent" else None)
table("System vs baseline", lambda r: r["group"] if r["kind"] == "system" else None)
table("Hard cases", lambda r: r["name"] if r["kind"] == "hard" else None)

multi = [r for r in rows if r["group"] == "multi-agent"]
total = sum(r["tokens_in"] + r["tokens_out"] for r in multi) or 1
print("\n## Multi-agent: share per node (per run)\n| Node | Tokens | Share | LLM calls | Time (s) |\n|---|---|---|---|---|")
for node in dict.fromkeys(n for r in multi for n in r.get("nodes", {})):
    parts = [r.get("nodes", {}).get(node, {}) for r in multi]
    tok = [p.get("tokens_in", 0) + p.get("tokens_out", 0) for p in parts]
    print(f"| {node} | {mean(tok):.0f} | {sum(tok) / total:.0%} | {mean(p.get('llm_calls', 0) for p in parts):.1f} | {mean(p.get('seconds', 0) for p in parts):.1f} |")
if multi:
    print(f"\nCritic revisions per run: {spread([r.get('revisions', 0) for r in multi])}")
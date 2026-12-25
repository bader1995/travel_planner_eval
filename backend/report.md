Model llama3.1:8b, 10 trials, 2026-12-25, mock flight/hotel data

## Each agent alone
| Name | n | Success | 95% CI | Tokens | Time (s) | LLM calls | Judge |
|---|---|---|---|---|---|---|---|
| intake | 20 | 100% | 84%-100% | 318.0 ± 36.9 | 3.3 ± 1.6 | 1.0 ± 0.0 | - |
| supervisor | 20 | 100% | 84%-100% | 149.0 ± 0.0 | 1.4 ± 0.2 | 1.0 ± 0.0 | - |
| flight_agent | 10 | 90% | 60%-98% | 2670.7 ± 124.9 | 17.5 ± 1.4 | 6.0 ± 0.0 | - |
| hotel_agent | 10 | 100% | 72%-100% | 2290.8 ± 21.6 | 10.9 ± 0.8 | 6.0 ± 0.0 | - |
| activity_agent | 10 | 100% | 72%-100% | 3428.4 ± 180.6 | 49.6 ± 10.9 | 7.2 ± 0.4 | 0.4 ± 0.1 |
| planner_agent | 10 | 0% | 0%-28% | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | - |
| critic_agent | 20 | 100% | 84%-100% | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | - |
| writer_agent | 10 | 100% | 72%-100% | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.6 ± 0.0 |

## System vs baseline
| Name | n | Success | 95% CI | Tokens | Time (s) | LLM calls | Judge |
|---|---|---|---|---|---|---|---|
| multi-agent | 30 | 0% | 0%-11% | 24936.5 ± 4003.0 | 200.9 ± 80.2 | 54.9 ± 7.3 | 0.1 ± 0.1 |
| single-agent | 30 | 0% | 0%-11% | 833.6 ± 41.1 | 12.8 ± 2.5 | 1.0 ± 0.0 | 0.3 ± 0.1 |

## Hard cases
| Name | n | Success | 95% CI | Tokens | Time (s) | LLM calls | Judge |
|---|---|---|---|---|---|---|---|
| impossible budget | 10 | 40% | 17%-69% | 22704.2 ± 5375.3 | 164.6 ± 19.9 | 47.7 ± 9.3 | - |
| return before departure | 10 | 100% | 72%-100% | 354.0 ± 0.0 | 4.5 ± 0.1 | 1.0 ± 0.0 | - |
| missing dates and budget | 10 | 100% | 72%-100% | 282.0 ± 0.0 | 1.8 ± 0.0 | 1.0 ± 0.0 | - |
| flight API down | 10 | 100% | 72%-100% | 13672.5 ± 478.9 | 134.9 ± 7.9 | 35.6 ± 1.9 | - |
| hotel API down | 10 | 100% | 72%-100% | 15086.9 ± 2727.5 | 137.0 ± 21.4 | 39.1 ± 6.0 | - |

## Multi-agent: share per node (per run)
| Node | Tokens | Share | LLM calls | Time (s) |
|---|---|---|---|---|
| intake | 354 | 1% | 1.0 | 4.7 |
| supervisor | 970 | 4% | 4.7 | 9.0 |
| flight_agent | 7272 | 29% | 16.2 | 39.3 |
| hotel_agent | 6930 | 28% | 16.6 | 32.6 |
| activity_agent | 9411 | 38% | 16.4 | 115.2 |
| planner_agent | 0 | 0% | 0.0 | 0.0 |
| critic_agent | 0 | 0% | 0.0 | 0.0 |
| writer_agent | 0 | 0% | 0.0 | 0.0 |

Critic revisions per run: 2.0 ± 0.0

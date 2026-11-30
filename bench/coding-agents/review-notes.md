# Manual review of passing diffs (things tests did not catch)

| Run | Verdict | Note |
|---|---|---|
| qwen36 h3_nara r1 | **pass tests, reject** | Invented a `DAY_EXCLUDE` entry ("2026-04-07": Kintetsu Nara line) nobody asked for — silent production data change. Claude left it empty. |
| qwen36 h2_ties r1 | accept | Clear; title shows BYE for no opponent (spec didn't say; fine). |
| qwen36 m4_quiet_hours r1 | accept (minor) | Early-date shift subtracts 60 min via `date.min`; crashes only if quiet_end < 01:00. |
| qwen36 m1_swap_dedupe r1 | accept | Clean greedy filter. |
| qwen36 m5_dup_ids r1 | accept | Clean. |
| claude h2_ties r1 | accept (better than spec) | Result words in a table; rounds points before comparing (avoids float-tie bugs); shows W-L-T record. |
| qwen36/qwen38 h1 (3 of 5 runs) | reject | Copied ESPN code to espn.py but left the originals in copilot.py (two copies). Deleting a large block is the edit local models skip. |

## Invented config entry on h3 (checked across every setup)
| Setup | h3 runs with an invented `DAY_EXCLUDE` date |
|---|---|
| Qwen 3.6 alone | 3 / 3 |
| Qwen 3.8 alone | 0 / 2 |
| Hybrid (Claude plan + review) | 1 / 1 — Claude's review approved it |
| Cascade, Claude reviewer | 0 / 1 |
| Cascade, Haiku reviewer | 1 / 1 — Haiku's review approved it |
| Claude alone | 0 / 1 |
Hidden tests passed in all of them. Counted as **rejected** in the headline numbers.

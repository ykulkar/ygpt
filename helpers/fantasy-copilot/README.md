# Fantasy Copilot

Watches my Sleeper fantasy football league and pushes alerts to my phone over the self-hosted ntfy server (the same one Trip Copilot uses). It only reads from Sleeper's public API; I make the roster moves myself.

Runs hourly (`ops/systemd/user/fantasy-copilot.timer`). Alerts, US Pacific time:

| When | Alert |
|---|---|
| Any run | A starter is Out/Doubtful/IR, on a bye, or a slot is empty, with the best healthy bench sub by projection; **⚠️ verify** when Sleeper and ESPN disagree |
| Thu 14:00, Sun 08:00, Mon 14:00 | Lineup check before kickoff, plus bench players projected 3+ points over a starter |
| Tue 08:00 | Last week graded: my lineup vs the rule vs best possible, my overrides, each suggestion right/wrong, which source was right on conflicts |
| Tue 18:00 | Unowned free agents trending in adds across Sleeper |

Setup: copy `config.example.json` to `config.json` (kept out of git) and fill in your IDs and ntfy topic. Manual runs: `copilot.py lock|waivers|recap [--dry]`.

Runtime files (`config.json`, `state.json`, `events.jsonl`, `players.json`) stay on the machine.

## Verification and grading
- **Two sources.** Sleeper injury status is cross-checked against ESPN's injury report (ESPN id join, then name + team). Disagreement → a "verify" alert; I decide.
- **Ledger.** Sent suggestions (`ledger/suggestions/`), every change in source agreement (`ledger/xcheck.jsonl`) and graded weeks (`ledger/results/`) stay on the machine.
- **Grading.** `copilot.py backtest N` grades weeks 1..N from history; `copilot.py report` prints the season summary (see [docs/evals.md](../../docs/evals.md#7-fantasy-lineup-advice-vs-my-own-calls-fantasy-copilot)).

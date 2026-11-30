# Human-judgement log (harness and test corrections)

Every change to the harness or hidden tests after a run, why, and what was re-graded.

1. **Local thinking mode swallowed edits (harness).** Qwen 3.6 wrote its edit blocks inside its hidden "thinking"
   output and returned an empty answer, so Aider applied nothing (e3, e4 pilot). Not a capability failure → set
   `think: false` for both local models, discarded all local runs, restarted. Runs also got 3-4x faster.
2. **Compass test too weak (test).** Qwen returned a 16-point compass ("NNE"…) where the spec says 8; the original
   test only used points exactly on the 8 directions, so it passed. Added in-between angles; re-graded all e4 runs
   (Claude still passes, Qwen now fails).
3. **"TIED" test too literal (test).** Claude put result words in a lookup table (`RESULT_WORD`), a better design,
   but the test searched for "TIED" inside `run()` only. Now searches the module; re-graded all h2 runs.
4. **Missed a broken call site (test).** Qwen added a required parameter to `grade_week()` and updated only one of
   its two callers, so `backtest()` would crash. Tests passed that part. Added an AST check that every call site in
   the module passes all required arguments; re-graded all m2 runs.
5. **Wrong expected value (test).** m3 expected QB bias 0; the correct start-weighted bias is (+4 − 2)/2 = +1.0.
   Qwen was right, the test was wrong. Fixed; re-graded all m3 runs.
6. **Generic call-site check added to every task** (`test_generic.py`), after finding 4. Verified it passes on both
   untouched fixtures. All runs are re-graded with the final tests at the end.
7. **Claude usage limit hit mid-benchmark (harness).** The local Claude CLI hit the 5-hour plan limit; Claude's m5
   run and all 24 hybrid runs had failed plan/review calls (hybrid silently became "Qwen with no plan"). All
   discarded. The runner now raises on any Claude error instead of recording a result; hybrid reruns after the
   reset with 1 repetition to stay under the limit.

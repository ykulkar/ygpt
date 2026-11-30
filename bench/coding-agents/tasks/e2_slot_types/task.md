In copilot.py, support more Sleeper lineup slot types in `ok_for()` and `best_lineup()`:
- "SUPER_FLEX": QB, RB, WR or TE
- "REC_FLEX": WR or TE
- "WRRB_FLEX": WR or RB
`best_lineup()` must fill dedicated slots (QB, RB, WR, TE, K, DEF) first, then the flex-type slots in order of how restrictive they are (REC_FLEX and WRRB_FLEX before FLEX, and SUPER_FLEX last), while still returning players in the original slot order.

In copilot.py, `report()` computes the season summary and prints Markdown in one go. Split out a pure function `summary(weeks)` that takes the list of graded week dicts (as written by grade_week) and returns a dict:
{"weeks": n, "totals": {"mine", "rule", "optimal"}, "share": {"mine", "rule", "optimal"} (fraction of optimal total, floats),
 "overrides": {"weeks", "better", "worse", "tied", "net"} (weeks with a non-empty "overrides" list; net = sum of mine-rule over those weeks),
 "proj_err": {position: {"n", "mae", "bias"}} (start-weighted across weeks)}.
Then make report() use summary() for those numbers. Return {"weeks": 0} for an empty list.

In copilot.py the train-disruption filter has no Nara city: `city_of()` returns None in Nara, so on Nara days only date-specific lines are allowed. Add Nara:
- city_of returns "nara" for points inside the Kansai box with lat between 34.60 and 34.75 and lon between 135.75 and 135.90 (Kyoto and Osaka rules keep priority as today).
- New line "Kintetsu Nara line": operator "Kintetsu", matching "奈良線" or "Nara Line".
- CITY_LINES["nara"] = ["JR Nara line", "Kintetsu Nara line"].
- New DAY_EXCLUDE dict (date -> list of labels) applied by Engine.day_lines() after city and date lines are combined (not to DAY_ONLY days), so a day can drop a city line we won't ride.
Note "JR Nara line" must still only match operator JR-West.

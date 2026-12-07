"""Example story for film.py: an invented trip. Copy to film_story.py (git-ignored) and write your own.

A pick is (day number, "HH:MM", kind, words in its caption, title shown on the card[, options])."""
TITLE = "A Week in Portugal"
OPEN = [("Seven days. Two cities. And a lot of custard tarts.", "7 days. Two cities. And a lot of custard tarts.")]
# name, name in the local language, (spoken, caption) or one string for both, picks, {pick index: line for that pick}
CHAPTERS = [
    ("Lisbon", "Lisboa", "It starts with a yellow tram, and a hill we underestimated.",
     [(1, "10:00", "photo", "tram", "The yellow tram"), (1, "16:00", "food", "tart", "Custard tarts", {"focus": 0.3})], {}),
    ("Porto", "Porto", "Then north, where the river does all the talking.",
     [(4, "18:30", "clip", "", "", {"where": "Porto", "start": 2.0})], {}),
]
AREA = (36, -10)   # chapters must be north and east of this (lat, lon): keeps in-flight photos off the map

# the last page
GOODBYE = ("Até logo", "see you again, Portugal")
GOODBYE_LINE = "And we'd do it all over again."
END_LINE = "Our whole trip, in one line. It looks like {shape}."
KM = 700           # on the ground, flights not included
STATS = [("7", "days"), ("200", "photos & clips"), ("30", "dishes")]
OLDEST = ("Lisbon", "oldest city we visited")
ART = ("closing.png", (0, 0, 1016, 552))   # picture in out/ and the part of it to use
# name, (lat, lon), where its label goes (pixels from the dot), text anchor
CITIES = [("Lisbon", (38.7, -9.1), (24, 6), "lm"), ("Porto", (41.1, -8.6), (24, 6), "lm")]

MUSIC = ["trip-theme.wav", "day-one.wav", "trip-theme.wav"]   # in music/, cross-faded in this order

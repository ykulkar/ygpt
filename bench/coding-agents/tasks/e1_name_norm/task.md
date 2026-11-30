In copilot.py, `nm()` normalises player names for joining Sleeper to ESPN. Extend it so that it also:
- folds accented letters to plain ASCII (e.g. "José Ramírez" -> "jose ramirez"),
- collapses runs of whitespace to a single space and trims leading/trailing whitespace (also before the Jr./Sr./II/III/IV/V suffix check, so "  Marvin  Harrison Jr. " -> "marvin harrison").
Keep the existing behaviour (lower-case, drop . ' ’ and -, strip the suffix, None -> "").

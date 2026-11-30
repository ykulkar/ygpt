In copilot.py, next to `hav_km`, add two helpers:
- `bearing_deg(a, b)`: initial great-circle bearing in degrees from point a to point b (each a (lat, lon) tuple), in [0, 360).
- `compass(a, b)`: that bearing as one of "N", "NE", "E", "SE", "S", "SW", "W", "NW" (each sector 45° wide, centred on the direction, so 0° ± 22.5° is "N").

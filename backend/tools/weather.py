"""Weather tool: location string → current conditions via Open-Meteo (no API key)."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from typing import Any, Optional

from tools.tool_cache import TtlCache, cache_key

# Geocoding and forecast APIs (no key required). Reverse geocode turns a
# device coordinate into a city name for the chat home.
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
REVERSE_URL = "https://api.bigdatacloud.net/data/reverse-geocode-client"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# Places do not move. Forecasts do. Failures stay uncached so the next call retries.
_GEO_CACHE = TtlCache(ttl_sec=6 * 3600, max_entries=128)
_FORECAST_CACHE = TtlCache(ttl_sec=600, max_entries=128)

# WMO weather codes (subset for readable summary)
WEATHER_DESCRIPTIONS = {
    0: "clear",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "foggy",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "drizzle",
    55: "dense drizzle",
    61: "slight rain",
    63: "rain",
    65: "heavy rain",
    71: "slight snow",
    73: "snow",
    75: "heavy snow",
    80: "slight rain showers",
    81: "rain showers",
    82: "heavy rain showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "thunderstorm with heavy hail",
}

_WEATHER_BODY_MAX = 100_000


def _read_json(resp: Any) -> Any:
    raw = resp.read(_WEATHER_BODY_MAX + 1)
    if len(raw) > _WEATHER_BODY_MAX:
        raise ValueError("weather response is too large")
    return json.loads(raw.decode("utf-8"))


def _geocode(location: str) -> Optional[tuple[float, float, str]]:
    """Resolve location string to (lat, lon, display_name). Returns None if not found."""
    location = (location or "").strip()
    if not location:
        return None
    key = cache_key(location)
    cached = _GEO_CACHE.get(key)
    if isinstance(cached, tuple) and len(cached) == 3:
        return cached
    params = urllib.parse.urlencode({"name": location, "count": 1})
    url = f"{GEOCODE_URL}?{params}"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = _read_json(resp)
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("error"):
        return None
    results = data.get("results") or []
    if not results:
        return None
    r = results[0]
    lat = r.get("latitude")
    lon = r.get("longitude")
    name = str(r.get("name") or "").strip() or location
    if lat is None or lon is None or not str(name).strip():
        return None
    found = (float(lat), float(lon), str(name))
    _GEO_CACHE.put(key, found)
    return found


def _reverse_geocode(lat: float, lon: float) -> Optional[str]:
    """Nearest city for a device coordinate. None when the lookup fails."""
    key = cache_key("rev", f"{float(lat):.3f}", f"{float(lon):.3f}")
    cached = _GEO_CACHE.get(key)
    if isinstance(cached, str) and cached:
        return cached
    params = urllib.parse.urlencode(
        {
            "latitude": f"{float(lat):.4f}",
            "longitude": f"{float(lon):.4f}",
            "localityLanguage": "en",
        }
    )
    url = f"{REVERSE_URL}?{params}"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = _read_json(resp)
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("error"):
        return None
    name = str(data.get("city") or data.get("locality") or "").strip()
    if not name or len(name) > 80:
        return None
    _GEO_CACHE.put(key, name)
    return name


def _forecast_has_observation(payload: object) -> bool:
    """An empty object or a blank current block is not a forecast worth keeping."""
    if not isinstance(payload, dict) or payload.get("error"):
        return False
    current = payload.get("current")
    if not isinstance(current, dict):
        return False
    for key in ("temperature_2m", "relative_humidity_2m", "weather_code", "wind_speed_10m"):
        value = current.get(key)
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return True
    return False


def _fetch_weather_json(lat: float, lon: float, *, fahrenheit: bool = False) -> Optional[dict]:
    """Get current weather for lat/lon from Open-Meteo JSON API (no library required)."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
    }
    if fahrenheit:
        params["temperature_unit"] = "fahrenheit"
    key = cache_key(f"{float(lat):.4f}", f"{float(lon):.4f}", "f" if fahrenheit else "c")
    cached = _FORECAST_CACHE.get(key)
    if isinstance(cached, dict):
        return cached
    url = f"{FORECAST_URL}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            payload = _read_json(resp)
    except Exception:
        return None
    if _forecast_has_observation(payload):
        _FORECAST_CACHE.put(key, payload)
        return payload
    return None


def _conditions(name: str, data: Optional[dict], *, fahrenheit: bool) -> dict:
    if not data:
        message = f"Weather unavailable for {name}."
        return {"result": message, "brief": {"ok": False, "place": name, "error": message}}

    current = data.get("current") or {}
    temp = current.get("temperature_2m")
    unit = (data.get("current_units") or {}).get("temperature_2m", "°F" if fahrenheit else "°C")
    humidity = current.get("relative_humidity_2m")
    code = current.get("weather_code", 0)
    wind = current.get("wind_speed_10m")
    wind_unit = (data.get("current_units") or {}).get("wind_speed_10m", "km/h")

    desc = WEATHER_DESCRIPTIONS.get(int(code) if code is not None else 0, f"code {code}")
    parts = [f"{name}: {desc}"]
    if temp is not None:
        parts.append(f" {temp}{unit}")
    if humidity is not None:
        parts.append(f", humidity {humidity}%")
    if wind is not None:
        parts.append(f", wind {wind} {wind_unit}")
    rounded = None if temp is None else int(round(float(temp)))
    return {
        "result": "".join(parts).strip(),
        "brief": {
            "ok": True,
            "place": name,
            "summary": desc,
            "temperature": rounded,
            "unit": unit,
        },
    }


def weather_lookup(location: str, *, fahrenheit: bool = False) -> dict:
    """
    Current conditions for a city or place.

    `result` is the sentence the chat tool already returns.
    `brief` is the short home-screen line: summary, rounded temperature, place.
    """
    loc = _geocode(location)
    if not loc:
        message = f"Could not find location: {location!r}. Try a city name or place."
        return {"result": message, "brief": {"ok": False, "error": message}}
    lat, lon, name = loc
    return _conditions(name, _fetch_weather_json(lat, lon, fahrenheit=fahrenheit), fahrenheit=fahrenheit)


def weather_at(latitude: float, longitude: float, *, fahrenheit: bool = False) -> dict:
    """Current conditions for a device coordinate. The place name is the nearest city."""
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError):
        message = "Could not read this device's location."
        return {"result": message, "brief": {"ok": False, "error": message}}
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        message = "Could not read this device's location."
        return {"result": message, "brief": {"ok": False, "error": message}}
    name = _reverse_geocode(lat, lon)
    if not name:
        message = "Could not find a place for this location."
        return {"result": message, "brief": {"ok": False, "error": message}}
    return _conditions(name, _fetch_weather_json(lat, lon, fahrenheit=fahrenheit), fahrenheit=fahrenheit)


def get_weather(location: str) -> str:
    """
    Get current weather for a location (city name or place).
    Uses Open-Meteo JSON API; no API key required.
    Returns a short human-readable string or an error message.
    """
    return weather_lookup(location)["result"]


def _is_weather_or_temperature_query(message: str) -> bool:
    """True if the message is asking about weather, temperature, or forecast."""
    lower = (message or "").strip().lower()
    triggers = (
        "weather", "temperature", "temp ", "forecast", "how hot", "how cold",
        "degrees in", "degrees for", "current temp", "current temperature",
        "what's the temp", "whats the temp", "what's the temperature",
    )
    return any(t in lower for t in triggers)


def _extract_weather_location(message: str) -> Optional[str]:
    """Extract a place name from a weather/temperature-related message. Returns None if not relevant."""
    lower = (message or "").strip().lower()
    if not _is_weather_or_temperature_query(lower):
        return None
    # "temperature in X", "current temperature in South San Francisco", "weather in X", "forecast for X"
    for pattern in (
        r"(?:temperature|temp|weather|forecast)\s+(?:in|for|at)\s+([^?.!]+?)(?:\?|\.|!|$)",
        r"(?:in|for|at)\s+([^?.!]+?)\s*(?:\?|\.|!|$)(?=.*(?:weather|temperature|temp|forecast))",
        r"the\s+(?:weather|temperature|temp)\s+(?:in|for|at)\s+([^?.!]+?)(?:\?|\.|!|$)",
        r"current\s+(?:temperature|temp)[^?.!]*\s+(?:in|for|at)\s+([^?.!]+?)(?:\?|\.|!|$)",
        r"(?:in|for|at)\s+([^?.!]+?)\s*(?:\?|\.|!|$)",  # "in South San Francisco" with weather/temp elsewhere
    ):
        m = re.search(pattern, lower, re.IGNORECASE | re.DOTALL)
        if m:
            loc = m.group(1).strip().strip(".,;:")
            if loc and len(loc) <= 80 and loc not in ("it", "there", "here"):
                return loc
    # "what's the weather/temp" with optional "in X" before or after
    rest = re.sub(
        r"(?:what'?s?\s+the\s+)?(?:weather|temperature|temp)(?:\s+in|\s+for|\s+at)?\s*",
        "", lower, flags=re.IGNORECASE
    )
    rest = re.sub(r"^(?:in|for|at)\s*", "", rest.strip()).strip(".,;? ")
    if rest and len(rest) <= 80:
        return rest
    return "current location"


def _location_from_recent_turns(recent_turns: Optional[list[dict]]) -> Optional[str]:
    """
    Try to get a location from the conversation (e.g. last weather tool or last message mentioning a place).
    So follow-ups like "what's the exact temperature?" use the same place (e.g. San Francisco).
    """
    if not recent_turns:
        return None
    # Look at the last few messages (newest first)
    for m in reversed(recent_turns[-10:]):
        content = (m.get("content") or "").strip()
        role = (m.get("role") or "").strip().lower()
        # Last weather tool: we stored {"name":"weather","input":"San Francisco","result":"..."}
        if role == "tool" and content:
            try:
                data = json.loads(content)
                if data.get("name") == "weather" and data.get("input"):
                    return data.get("input")
            except (json.JSONDecodeError, TypeError):
                pass
        # User or assistant mentioned "in X" / "for X" (simple place extraction)
        if role in ("user", "assistant") and content:
            match = re.search(
                r"(?:weather|temperature|temp|forecast)\s+(?:in|for|at)\s+([^?.!,]+?)(?:\?|\.|!|,|$)",
                content, re.IGNORECASE
            )
            if match:
                loc = match.group(1).strip().strip(".,;:")
                if loc and len(loc) <= 80:
                    return loc
    return None


def try_weather_tool(
    message: str,
    recent_turns: Optional[list[dict]] = None,
) -> Optional[tuple[str, str]]:
    """
    If message looks like a weather query, return (location, tool_result). Else None.
    When the message doesn't name a place (e.g. "what's the exact temperature?"), use
    recent_turns to get the last location from this conversation.
    """
    location = _extract_weather_location(message or "")
    if not location:
        return None
    if location == "current location":
        location = _location_from_recent_turns(recent_turns)
        if not location:
            return None
    result = get_weather(location)
    return (location, result)

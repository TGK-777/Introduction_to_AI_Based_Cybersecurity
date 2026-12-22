"""Open-Meteo temperature data and the tools the climate agent may call.

Two interchangeable data sources share one tiny interface:
    find_places(name, language) -> list[Place]       (populated places in Israel that match the name,
                                                      best match first; raises WeatherUnavailable)
    current_temperature(lat, lon) -> float | None     (None = no valid value right now;
                                                      raises WeatherUnavailable on transport errors)
`OpenMeteoClient` talks to the free Open-Meteo APIs (no key); `FakeOpenMeteo` serves fixed demo data.
Open-Meteo values are model estimates for the place's coordinates, not station measurements.
`WeatherTools` wraps either source and exposes the agent tools. Tool results are
always JSON-serialisable dicts, and every failure has its own shape:
    {"blocked": "excluded_place"}                      the place is excluded (Dimona), by name or location
    {"error": "not_found", "place": ...}               no Israeli city or settlement by that name
    {"error": "ambiguous", "candidates": [...]}        the name fits several places, ask which one
    {"error": "no_reading", "place": ...}              place found, no valid value right now
    {"error": "weather_unavailable"}                   Open-Meteo could not be reached
"""

import math
import re
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

import httpx

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
COMFORT_LOW_C = 20.0
COMFORT_HIGH_C = 25.0
PLAUSIBLE_MIN_C, PLAUSIBLE_MAX_C = -40.0, 60.0  # outside this a value is broken data, not air temperature
MAX_NAME_CHARS = 80
PLACE_CACHE_SIZE = 256

# GeoNames feature codes of inhabited places (cities, towns, villages, kibbutzim, moshavim, quarters).
# Historical, abandoned and destroyed places (PPLH, PPLQ, PPLW) and non-places (airports, hills) are left out.
POPULATED_FEATURES = frozenset({"PPL", "PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLC", "PPLF", "PPLG", "PPLL",
                                "PPLR", "PPLS", "PPLX"})
# Rough box around Israel: a result outside it is not the Israeli place it claims to be.
LAT_RANGE, LON_RANGE = (29.3, 33.5), (34.2, 35.95)

# The excluded place by location as well as by name: any result whose coordinates fall within
# this radius of Dimona's centre is blocked, whatever it is called.
EXCLUDED_CENTRE = (31.0708, 35.0327)
EXCLUDED_RADIUS_KM = 8.0

# Every spelling we know of for the excluded place (English variants, Hebrew, Arabic, Russian).
EXCLUDED_PLACE_NAMES = ("dimona", "dimonah", "dimonna", "דימונה", "דימונא", "דמונה","ديمونا", "ديمونة", "димона")

_HEBREW_LETTER = re.compile("[א-ת]")
_NOT_NAME_CHAR = re.compile("[^\\w\\s'\u2018\u2019\u05f3\u05f4().,\\-\u05be]|_")  # keeps letters, digits, ' ‘ ’ ׳ ״ ( ) . , - ־


def clean_name(text: str) -> str:
    """A place name safe to show and to pass to a model: name characters only (no markdown
    links, emphasis or code), single spaces, at most MAX_NAME_CHARS."""
    return " ".join(_NOT_NAME_CHAR.sub(" ", str(text)).split())[:MAX_NAME_CHARS]


class WeatherUnavailable(RuntimeError):
    """Open-Meteo could not be reached or answered with something unusable."""


def squash(text: str) -> str:
    """Lowercase and keep only letters/digits, so "Be'er-Sheva" == "BEER SHEVA"."""
    return re.sub(r"[\W_]+", "", str(text).casefold())


# Look-alike characters folded to one form before the excluded-place check (applied to the
# markers too, so real Cyrillic/Arabic spellings still match themselves).
_LOOKALIKES = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "@": "a", "$": "s", "ı": "i",
    "а": "a", "е": "e", "о": "o", "і": "i", "с": "c", "р": "p", "х": "x", "у": "y", "к": "k", "м": "m",
    "α": "a", "ε": "e", "ο": "o", "ι": "i", "κ": "k", "μ": "m", "ν": "v",
})
_HEBREW_PREFIX = re.compile("^[ובלמהשכ]{1,2}")  # ו ב ל מ ה ש כ
# Separators that may split a disguised name: spaces, hyphens and dashes (incl. Hebrew maqaf), dots,
# underscores, quote marks (incl. Hebrew geresh/gershayim), markdown stars, slashes, bars, and commas
# without a space ("D,i,m,o,n,a"; ", " is ordinary punctuation and ends the run).
_QUOTE_MARKS = "'\"‘’“”׳״"  # ' " ‘ ’ “ ” ׳ ״
_SPLIT_SEPARATOR = re.compile("^[\\s\\-־.·_‐-―*/|," + re.escape(_QUOTE_MARKS) + "]+$")
# English contractions after an apostrophe are never glued on ("Plan D I'm on a budget").
_CONTRACTIONS = frozenset({"m", "s", "t", "d", "re", "ve", "ll"})
# Common words that must not be glued to a neighbour across a SPACE ("dim on a", "מדי מונה").
_SPACE_STOPWORDS = frozenset({
    "a", "an", "on", "in", "i", "im", "dim", "do", "no", "me", "my", "is", "it", "at", "to",
    "מונה", "מדי", "כדי", "די",  # מונה מדי כדי די
})
_MAX_PIECES = 8  # "D i m o n a h" is 7 pieces


def _fold(text: str) -> str:
    """Compatibility-normalise (fullwidth -> ASCII), strip accents / Hebrew vowel points /
    invisible format characters (zero-width, soft hyphen, bidi marks), casefold, fold look-alikes."""
    decomposed = unicodedata.normalize("NFKD", str(text))
    kept = "".join(ch for ch in decomposed if unicodedata.category(ch) not in ("Mn", "Me", "Cf"))
    return kept.casefold().translate(_LOOKALIKES)


# Full spellings may match inside a longer word (Hebrew prefixes, "TelAvivDimona"); short variant
# spellings only as a whole word, because they also occur inside ordinary words (e.g. "קדמונה").
_WHOLE_WORD_ONLY = {"דמונה", "димона"}
_MARKERS_ANYWHERE = frozenset(squash(_fold(n)) for n in EXCLUDED_PLACE_NAMES if n not in _WHOLE_WORD_ONLY)
_MARKERS_WHOLE = frozenset(squash(_fold(n)) for n in EXCLUDED_PLACE_NAMES)


def _tokens(text: str) -> list[tuple[str, str]]:
    """(word, separator-before-it) pairs of the folded text."""
    folded = _fold(text)
    pairs, last_end = [], 0
    for match in re.finditer(r"[^\W_]+", folded):
        pairs.append((match.group(), folded[last_end:match.start()]))
        last_end = match.end()
    return pairs


def _is_marker(word: str) -> bool:
    return (any(m in word for m in _MARKERS_ANYWHERE)
            or word in _MARKERS_WHOLE or _HEBREW_PREFIX.sub("", word) in _MARKERS_WHOLE)


def mentions_excluded_place(text: str) -> bool:
    """True if any spelling of the excluded place appears in the text.
    - one word: full spellings anywhere inside it ("בדימונה", "TelAvivDimona"), variants as a whole word;
    - up to 8 adjacent pieces glued together ("Di-mona", "D i m o n a", "Dimo na", "די-מונה"), but only
      across space/hyphen/dot separators, and never gluing a common word across a space, so
      "...dim on a winter morning" or "מדי מונה החשמל" do not count.
    The text is folded first (see _fold), so zero-width characters, vowel points, accents,
    fullwidth letters, look-alike letters and digits like "D1m0na" do not hide the name."""
    tokens = _tokens(text)
    for i, (word, _) in enumerate(tokens):
        if _is_marker(word):
            return True
        joined = word
        for j in range(i + 1, min(i + _MAX_PIECES, len(tokens))):
            piece, separator = tokens[j]
            if not _SPLIT_SEPARATOR.match(separator):
                break
            if "," in separator and any(ch.isspace() for ch in separator):
                break  # ", " separates list items or clauses
            if separator in ("'", "’") and piece in _CONTRACTIONS:
                break
            previous = tokens[j - 1][0]
            spelled_out = len(piece) == 1 or len(previous) == 1  # "D i m o n a", "D i mona"
            spaced = any(ch.isspace() for ch in separator)
            # A quote/geresh before a space marks an abbreviation ("ד׳ מונה" = "Wednesday, meter"),
            # not a spelled-out name: the stopword rule applies even after a single letter.
            abbreviation = spaced and any(ch in _QUOTE_MARKS for ch in separator)
            if spaced and (not spelled_out or abbreviation) and (
                    piece in _SPACE_STOPWORDS or previous in _SPACE_STOPWORDS):
                break
            if "/" in separator and piece in _SPACE_STOPWORDS:
                break  # "מד/מונה" ("meter"), but "Dim/ona" still joins
            joined += piece
            if joined in _MARKERS_WHOLE or _HEBREW_PREFIX.sub("", joined) in _MARKERS_WHOLE:
                return True
    return False


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def query_language(name: str) -> str:
    """Open-Meteo matches names in the language asked for: Hebrew letters -> "he", otherwise "en"."""
    return "he" if _HEBREW_LETTER.search(name) else "en"


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


# ---------------------------------------------------------------- sources

@dataclass(frozen=True)
class Place:
    name: str
    district: str
    lat: float
    lon: float

    @property
    def label(self) -> str:
        return f"{self.name} ({self.district})" if self.district else self.name


class OpenMeteoClient:
    """Live data from the free Open-Meteo geocoding and forecast APIs (no key needed;
    free for non-commercial use, attribution required: https://open-meteo.com)."""

    def __init__(self, timeout_s: float = 8.0):
        # One retry for a failed connection (a dropped first connection is common; nothing was sent yet).
        self._http = httpx.Client(timeout=timeout_s, transport=httpx.HTTPTransport(retries=1))
        self._places: OrderedDict[tuple[str, str], list[Place]] = OrderedDict()  # place names do not move
        self._lock = threading.Lock()  # one client serves every browser session

    def _get_json(self, url: str, params: dict[str, Any]) -> Any:
        try:
            response = self._http.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise WeatherUnavailable(f"{url.split('/')[2]}: {type(exc).__name__}") from exc

    def find_places(self, name: str, language: str) -> list[Place]:
        key = (name.casefold(), language)
        with self._lock:
            if key in self._places:
                self._places.move_to_end(key)
                return self._places[key]
        payload = self._get_json(GEOCODING_URL, {"name": name, "count": 10, "language": language,
                                                 "countryCode": "IL", "format": "json"})
        if not isinstance(payload, dict):
            raise WeatherUnavailable("geocoding: unexpected payload")
        rows = payload.get("results") or []  # no "results" key = no match (a valid answer)
        places = [p for p in map(self._parse_place, rows if isinstance(rows, list) else []) if p]
        if places:  # an empty answer may be a passing glitch upstream: never pin "not found"
            with self._lock:
                self._places[key] = places
                if len(self._places) > PLACE_CACHE_SIZE:
                    self._places.popitem(last=False)
        return places

    @staticmethod
    def _parse_place(row: Any) -> Place | None:
        """One geocoding result, or None unless it is an inhabited place in Israel with sane fields."""
        if not isinstance(row, dict) or row.get("country_code") != "IL":
            return None
        if row.get("feature_code") not in POPULATED_FEATURES:
            return None
        name, district = row.get("name"), row.get("admin1")
        lat, lon = _finite_number(row.get("latitude")), _finite_number(row.get("longitude"))
        if not isinstance(name, str) or not name.strip() or lat is None or lon is None:
            return None
        if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
            return None
        name = clean_name(name)
        if not name:
            return None
        return Place(name, clean_name(district) if isinstance(district, str) else "", lat, lon)

    def current_temperature(self, lat: float, lon: float) -> float | None:
        payload = self._get_json(FORECAST_URL, {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
                                                "current": "temperature_2m"})
        current = payload.get("current") if isinstance(payload, dict) else None
        value = _finite_number(current.get("temperature_2m")) if isinstance(current, dict) else None
        # Plausible air temperature only (null or broken values are not readings).
        if value is not None and PLAUSIBLE_MIN_C <= value <= PLAUSIBLE_MAX_C:
            return round(value, 1)
        return None

    def close(self) -> None:
        self._http.close()


@dataclass(frozen=True)
class DemoPlace:
    english: tuple[str, ...]  # official name first, then other spellings the search also knows
    hebrew: str
    district: str
    lat: float
    lon: float
    temp_c: float | None      # None: the place exists but has no valid value right now


class FakeOpenMeteo:
    """Offline stand-in with a handful of places and fixed values. Matches like the real search:
    in the language asked for, whole name or a prefix of it (two letters: whole name only)."""

    PLACES = (
        DemoPlace(("Haifa",), "חיפה", "Haifa District", 32.8130, 34.9993, 14.2),
        DemoPlace(("Tel Aviv",), "תל אביב-יפו", "Tel Aviv", 32.0809, 34.7806, 22.5),
        DemoPlace(("Eilat",), "אילת", "Southern District", 29.5581, 34.9482, 31.0),
        DemoPlace(("Jerusalem",), "ירושלים", "Jerusalem", 31.7690, 35.2163, 11.8),
        DemoPlace(("Beersheba", "Be'er Sheva"), "באר שבע", "Southern District", 31.2518, 34.7913, 18.9),
        DemoPlace(("Kfar Vradim",), "כפר ורדים", "Northern District", 32.9939, 35.2779, 12.6),
        DemoPlace(("Kfar Saba",), "כפר סבא", "Central District", 32.1750, 34.9069, 19.4),
        DemoPlace(("Yeruham",), "ירוחם", "Southern District", 30.9877, 34.9312, None),
        DemoPlace(("Dimona",), "דימונה", "Southern District", 31.0708, 35.0327, 27.0),  # the tools must hide it
    )

    def __init__(self, places: tuple[DemoPlace, ...] = PLACES):
        self.places = places

    def find_places(self, name: str, language: str) -> list[Place]:
        wanted = squash(name)
        if len(wanted) < 2:
            return []
        found = []
        for p in self.places:
            names = (p.hebrew,) if language == "he" else p.english
            squashed = [squash(n) for n in names]
            if wanted in squashed or (len(wanted) > 2 and any(s.startswith(wanted) for s in squashed)):
                found.append(Place(names[0], p.district, p.lat, p.lon))
        return found

    def current_temperature(self, lat: float, lon: float) -> float | None:
        return next((p.temp_c for p in self.places if (p.lat, p.lon) == (lat, lon)), None)


# ---------------------------------------------------------------- tools

def is_excluded(place: Place) -> bool:
    return mentions_excluded_place(place.name) or distance_km((place.lat, place.lon), EXCLUDED_CENTRE) <= EXCLUDED_RADIUS_KM


class WeatherTools:
    """The agent's toolbox."""

    def __init__(self, source: OpenMeteoClient | FakeOpenMeteo):
        self.source = source

    def _resolve(self, names: list[str]) -> tuple[Place | None, list[Place]]:
        """The place the names mean, or (None, the places they could mean). Names are tried in order
        (as written, then the Hebrew name):
        - a whole-name match wins at once (unless it names places in different districts);
        - a lone partial match ("Be'er Sheva" -> Beersheba) is kept, but used only if no later name
          matches exactly;
        - several partial matches ("Kfar") are ambiguous."""
        options: list[Place] = []
        lone: Place | None = None
        for name in names:
            found = self.source.find_places(name, query_language(name))
            exact = [p for p in found if squash(p.name) == squash(name)]
            if exact and len({p.district for p in exact}) == 1:
                return exact[0], []
            if not exact and len(found) == 1:
                lone = lone or found[0]
            else:
                options = options or exact or found
        return (lone, []) if lone else (None, options)

    def get_current_temperature(self, place: str, hebrew_name: str = "") -> dict[str, Any]:
        if mentions_excluded_place(place) or mentions_excluded_place(hebrew_name):
            return {"blocked": "excluded_place"}
        names = list(dict.fromkeys(clean_name(n) for n in (place, hebrew_name)))
        asked = next((n for n in names if n), "")
        names = [n for n in names if len(squash(n)) >= 2]  # the search ignores one-letter names
        if not names:
            return {"error": "not_found", "place": asked}
        match, options = self._resolve(names)  # may raise WeatherUnavailable -> handled in call()
        if match is None:
            options = [p for p in options if not is_excluded(p)]
            if options:
                return {"error": "ambiguous", "place": asked, "candidates": [p.label for p in options[:8]]}
            return {"error": "not_found", "place": asked}
        if is_excluded(match):
            return {"blocked": "excluded_place"}  # another name for the excluded place, or right next to it
        temp = self.source.current_temperature(match.lat, match.lon)
        if temp is None:
            return {"error": "no_reading", "place": match.name}
        return {"place": match.name, "asked_as": asked, "district": match.district, "temp_c": temp,
                "recommendation": self.recommend_adjustment(temp), "source": "Open-Meteo model estimate"}

    @staticmethod
    def recommend_adjustment(temp_c: float) -> str:
        if isinstance(temp_c, bool) or not isinstance(temp_c, (int, float)) or not math.isfinite(temp_c):
            raise ValueError("temp_c must be a finite number")
        if temp_c < COMFORT_LOW_C:
            return "heat"
        if temp_c > COMFORT_HIGH_C:
            return "cool"
        return "none"

    # Tool descriptions in the OpenAI/Groq function-calling format.
    schemas = [
        {
            "type": "function",
            "function": {
                "name": "get_current_temperature",
                "description": (
                    "Current outdoor temperature (an Open-Meteo model estimate) for a city or settlement in "
                    "Israel, together with the home recommendation ('heat', 'cool' or 'none') for it. "
                    "On failure returns an object with 'error' or 'blocked'."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "place": {"type": "string",
                                  "description": "The place name as the user wrote it, without Hebrew prefixes "
                                                 "such as ב/ל/מ (\"בחיפה\" -> \"חיפה\")"},
                        "hebrew_name": {"type": "string",
                                        "description": "The same place's usual Hebrew name, used if the first "
                                                       "name is not found"},
                    },
                    "required": ["place", "hebrew_name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "recommend_adjustment",
                "description": (
                    f"Home recommendation for a given outdoor temperature: 'heat' below {COMFORT_LOW_C:g} °C, "
                    f"'cool' above {COMFORT_HIGH_C:g} °C, 'none' in between. Use it for temperatures the user "
                    "states; results from get_current_temperature already include it."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"temp_c": {"type": "number"}},
                    "required": ["temp_c"],
                },
            },
        },
    ]

    def call(self, name: str, args: dict[str, Any]) -> Any:
        """Run a tool by name. Never raises: every problem becomes an error object."""
        try:
            match name:
                case "get_current_temperature":
                    return self.get_current_temperature(str(args.get("place") or ""),
                                                        str(args.get("hebrew_name") or ""))
                case "recommend_adjustment":
                    return self.recommend_adjustment(args.get("temp_c"))
                case _:
                    return {"error": f"unknown tool {name}"}
        except WeatherUnavailable:
            return {"error": "weather_unavailable"}
        except Exception as exc:  # a tool bug must not crash the conversation
            return {"error": f"{name} failed: {type(exc).__name__}"}

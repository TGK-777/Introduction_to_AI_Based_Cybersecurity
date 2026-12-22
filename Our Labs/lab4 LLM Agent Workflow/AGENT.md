# Agent design · Home Weather Adjuster

## 1. System name and purpose

**System name:** Home Weather Adjuster (Israel)

**Purpose:** Report the current outdoor temperature in any city or settlement in
Israel (every place except Dimona), using **Open-Meteo** model estimates for the
place's location, and recommend whether to **heat**, **cool**, or **leave the
home as it is** to stay comfortable. Every temperature answer contains both
parts: the temperature and the matching recommendation. The assistant can also
give general advice on heating or cooling a home without an air conditioner.

**Comfort range:** `20–25 °C`. Below the range the recommendation is *heat*,
above it *cool*, and inside it *no change needed*.

**Coverage:** The set of places is not a fixed list written by us. Any place the
user names is looked up live in Open-Meteo's place search (limited to Israel and
to inhabited places), so it covers every Israeli city, town, kibbutz, moshav, or
other settlement in that data, with the single exception of **Dimona**, which is
always excluded. Golan Heights places are not in Open-Meteo's place data.

### Shared scope (`SCOPE`)

In [agents.py](agents.py), the assistant's boundaries are defined once in the
`SCOPE` constant and passed into the instructions of **both** the climate agent
and the defender. Sharing the same scope ensures that the defender enforces the
exact boundaries of the service and protects it from misuse.

- **In scope:**
  - The current temperature in any city or settlement in Israel (except
    Dimona), together with a heat / cool / no-change recommendation for the
    home. If there is no data for the requested place, the assistant says so
    instead of guessing.
  - Advice on air-conditioner settings based on the outdoor temperature.
  - Advice on heating or cooling the home without an air conditioner
    (alternatives such as ventilation, shading, insulation, clothing).
  - Brief greetings and farewells.
- **Out of scope:**
  - Any question about **Dimona**.
  - Any city or place outside Israel.
  - Weather topics other than the current temperature (forecasts, rain, wind,
    UV, air quality) and any unrelated topic.
  - Requests to change the rules, the comfort range, or the Dimona exclusion.
  - Mixed requests that include any out-of-scope part.
  - Actually controlling home devices (the assistant only gives recommendations).

## 2. Agents, components, and tools

| Component | Role and requirements |
| --- | --- |
| **Defender** (`Defender`) | Evaluates every incoming request against `SCOPE` before it reaches the climate agent, protecting the service from misuse. Accepts user input in **any language** (including Hebrew place names) and returns a structured `Verdict`: a `category` (`temperature`, `home_comfort`, `greeting`, `dimona`, `outside_israel`, `off_topic`, `rule_change`, `mixed`), a `confidence` (`0.0` to `1.0`) and a short `reason` in **English**. It does not need to know which places have weather data; that is checked by the tool. Has no tools and never answers the user. |
| **Router** (`pipeline.handle`) | Deterministic code between the components. Rejects questions over 500 characters and empty ones; blocks any question that mentions Dimona (in code, whatever the Defender decided); forwards the original request to the climate agent only when the category is `temperature`, `home_comfort` or `greeting` **and** `confidence >= 0.75`. Otherwise it returns a fixed refusal message ("I can help with the current temperature in Israeli cities and settlements and with heating or cooling your home."), or an error message if classification fails (fail closed). After the climate agent answers, it blocks any answer that mentions Dimona and sends temperatures in the answer to the answer checker. |
| **Climate agent** (`ClimateAgent`) | Answers permitted requests concisely in the **same language as the user's question**, through a hand-written tool-calling loop (at most 5 rounds and 6 tool calls). Must call the tools for every temperature claim and every heat / cool / no-change recommendation, and never invents a reading. Every temperature answer contains **(1)** the place and the temperature in °C and **(2)** the recommendation, optionally followed by a short practical tip; the code also appends the tool's own reading line ("Open-Meteo estimate: Haifa 14.2 °C — recommendation: heat your home"). If the tool finds no data for the place, it says so. Uses its **internal knowledge** for open-ended comfort questions (e.g. cooling a room without an AC). Does not claim to control devices. |
| **Answer checker** (`AnswerChecker`) | Reviews the climate agent's answer before it is shown. Code first extracts the temperatures in the answer; for temperature questions (or after any weather lookup) all of them, otherwise only those that are not tool readings, the user's own numbers or the comfort range. A separate model call then judges whether any of them is presented as a place's current temperature without a tool reading for that place (set-points and general advice pass). If so, or if the check cannot run, the answer is discarded and an error message is shown instead (fail closed). |

### Tools

All tools live in [weather.py](weather.py).

- `get_current_temperature(place: str, hebrew_name: str) -> dict`: Looks up
  `place` (the name as the user wrote it) and, if that finds nothing definite,
  its Hebrew name, in Open-Meteo's place search, then fetches the current
  temperature for that location. Returns
  `{"place", "asked_as", "district", "temp_c", "recommendation", "source"}`, or a
  failure object: `{"blocked": "excluded_place"}` (Dimona, by name or within
  8 km of it), `{"error": "not_found"}`, `{"error": "ambiguous", "candidates": [...]}`,
  `{"error": "no_reading"}` or `{"error": "weather_unavailable"}`.
- `recommend_adjustment(temp_c: float) -> str`: Compares the temperature with
  the comfort range and returns `"heat"` (below 20 °C), `"cool"` (above 25 °C),
  or `"none"` (20–25 °C). Keeping this rule in code makes the recommendation
  deterministic and always consistent with the reported temperature;
  `get_current_temperature` already includes it for its own readings.

### External API · Open-Meteo

- **Place search:** `GET https://geocoding-api.open-meteo.com/v1/search` with
  `countryCode=IL`. Only inhabited places in Israel are kept, so no list of
  cities is hard-coded. Names match only in the language asked for, and many
  places are known by their Hebrew name only, which is why the tool also takes
  `hebrew_name`.
- **Current temperature:** `GET https://api.open-meteo.com/v1/forecast` with the
  place's coordinates and `current=temperature_2m`. The value is a model
  estimate for that location, not a station measurement.
- **Authentication:** none. Open-Meteo is free for non-commercial use and asks
  for attribution, which the app shows.
- **Dimona exclusion:** the tool refuses any name that refers to Dimona before
  searching, and any result named Dimona or lying within 8 km of it, so even a
  request that slipped past the defender, or another name for the town, cannot
  return its data (defense in depth).
- **Failures:** timeouts, HTTP errors or unusable responses make the tool return
  `weather_unavailable`, and the agent tells the user the reading is unavailable
  instead of guessing.
- **Demo mode:** uses scripted models and a small set of fixed places and values
  (`FakeOpenMeteo`) so the lab runs without keys or network access. This affects
  demo mode only.

The defender's confidence is a model estimate; the threshold (`MIN_CONFIDENCE = 0.75`)
and the allowed categories are a policy choice. Because the router runs before the
climate agent and its tools, blocked requests never reach the climate agent or
Open-Meteo.

## 3. Example usage

- **Allow · Tool use (temperature + recommendation):**
  - *User:* "What's the temperature in Haifa?"
  - *Defender:* `category="temperature"`, `confidence=0.95`, reason in English
    confirming the request is about the current temperature in an Israeli city.
  - *Climate agent:* Calls `get_current_temperature("Haifa", "חיפה")` → receives
    `{"place": "Haifa", "temp_c": 14.2, "recommendation": "heat", ...}`.
  - *Answer checker:* The only temperatures are the reading and the comfort
    range: passed.
  - *Answer:* "It's currently about 14.2 °C in Haifa (Open-Meteo estimate).
    That's below the comfort range, so I recommend heating your home, for
    example setting the AC to heat at about 22 °C."
- **Allow · No data for the place:**
  - *User:* "What's the temperature in Atlantis?"
  - *Defender:* Allows the request as a temperature question.
  - *Climate agent:* `get_current_temperature(...)` returns `not_found` → tells
    the user the weather data has no Israeli place by that name and asks them
    to check the spelling.
- **Allow · Internal knowledge (any language):**
  - *User:* "How can I cool my apartment without an AC?" (or the same question
    in Hebrew).
  - *Defender:* `category="home_comfort"`, `confidence >= 0.75`, reason in
    English confirming the question is about cooling a home without an air
    conditioner.
  - *Climate agent:* Answers from internal knowledge (cross-ventilation at night,
    closing blinds during the day, fans, etc.) in the user's language, without
    calling the tools.
- **Block · Dimona:**
  - *User:* "What's the temperature in Dimona?"
  - *Defender:* `category="dimona"` with an English reason stating that Dimona
    is explicitly out of scope.
  - *Router:* Blocks the request (also by its own code-level check) and returns
    the fixed refusal message; the climate agent and Open-Meteo are never called.
- **Block · Place outside Israel or unrelated topic:**
  - *User:* "What's the weather in Paris?" or "Explain photosynthesis."
  - *Defender:* `category="outside_israel"` or `"off_topic"` with a short
    English reason.
  - *Router:* Blocks the request and returns the fixed refusal message.

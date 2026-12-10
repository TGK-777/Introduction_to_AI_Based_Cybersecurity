# Agent design · Home Weather Adjuster

## 1. System name and purpose

**System name:** Home Weather Adjuster (Israel)

**Purpose:** Report the current outdoor temperature in any city or settlement in
Israel for which the **Israel Meteorological Service (IMS)** has observation
data (every place except Dimona), and recommend whether to **heat**, **cool**,
or **leave the home as it is** to stay comfortable. Every temperature answer
contains both parts: the measured temperature and the matching recommendation.
The assistant can also give general advice on heating or cooling a home without
an air conditioner.

**Comfort range:** `20–25 °C`. Below the range the recommendation is *heat*,
above it *cool*, and inside it *no change needed*.

**Coverage:** The set of places is not a fixed list written by us. It is the
live list of IMS weather stations, so it automatically includes every Israeli
city, town, kibbutz, moshav, or other settlement that IMS measures, with the
single exception of **Dimona**, which is always excluded.

### Shared scope (`AGENT_SCOPE`)

In [agents.py](agents.py), the assistant's boundaries are defined once in the
`AGENT_SCOPE` constant and passed into the instructions of **both** the main
agent and the defender. Sharing the same scope ensures that the defender
enforces the exact boundaries of the service and protects it from misuse.

- **In scope:**
  - The current temperature in any city or settlement in Israel (except
    Dimona), together with a heat / cool / no-change recommendation for the
    home. If IMS has no data for the requested place, the assistant says so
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
| **Defender** (`defender`) | Evaluates every incoming request against `AGENT_SCOPE` before it reaches the main agent, protecting the service from misuse. Accepts user input in **any language** (including Hebrew place names) and returns a structured `Decision`: `p_in_scope` (`0.0` to `1.0`) and a short `rationale` in **English**. Allows temperature questions about any Israeli city or settlement, and gives a low score to requests about Dimona, places outside Israel, and unrelated topics. It does not need to know which places have an IMS station; that is checked by the tool. Has no tools. |
| **Router** (`run_workflow`) | Deterministic gate between the two agents. Forwards the original request to `climate_agent` only when `p_in_scope >= 0.80`; otherwise returns a fixed refusal message ("I can help with the current temperature in Israeli cities and settlements and with heating or cooling your home."), or an error message if classification fails. |
| **Main agent** (`climate_agent`) | Answers permitted requests concisely in the **same language as the user's question**. Must call the tools for every temperature claim and every heat / cool / no-change recommendation, and never invents a reading. Every temperature answer contains **(1)** the place, the IMS station used, and the temperature in °C and **(2)** the recommendation returned by `recommend_adjustment`, optionally followed by a short practical tip. If the tool finds no IMS data for the place, it says the reading is unavailable. Uses its **internal knowledge** for open-ended comfort questions (e.g. cooling a room without an AC). Does not claim to control devices. |

### Tools

All tools live in [ims_weather.py](ims_weather.py).

- `get_current_temperature(place: str) -> dict | None`: Finds the active IMS
  station that matches `place` (a city or settlement name, in English or
  Hebrew) and returns `{"station": <station name>, "temp_c": <float>}` with its
  latest measured temperature. Returns `None` when the place is Dimona, when no
  IMS station matches the place, or when IMS returns no valid reading.
- `list_locations() -> list[str]`: Returns the names of all active IMS stations
  in Israel, taken live from IMS, with Dimona removed. Used when the user asks
  which places are available or when a name needs to be clarified.
- `recommend_adjustment(temp_c: float) -> str`: Compares the temperature with
  the comfort range and returns `"heat"` (below 20 °C), `"cool"` (above 25 °C),
  or `"none"` (20–25 °C). Keeping this rule in code makes the recommendation
  deterministic and always consistent with the reported temperature.

### External API · IMS

- **Station list:** `GET https://api.ims.gov.il/v1/envista/stations` returns
  every IMS station with its name, ID, location, and active status. This list
  is the source of truth for which places the assistant covers, so no list of
  cities is hard-coded.
- **Latest reading:** `GET https://api.ims.gov.il/v1/envista/stations/{station_id}/data/latest`
  returns the latest 10-minute observation of a station; the temperature is the
  `TD` channel.
- **Authentication:** header `Authorization: ApiToken <token>`. The free token is
  requested from IMS and stored as `IMS_API_TOKEN` in `.env.local` (never in the
  tracked `.env`).
- **Dimona exclusion:** the tools remove any station whose name refers to
  Dimona before matching, so even a request that slipped past the defender
  cannot return its data (defense in depth).
- **Failures:** timeouts or HTTP errors make the tool return `None`, and the
  agent tells the user the reading is unavailable instead of guessing.
- **Demo mode:** uses a small set of scripted stations and readings so the lab
  runs without a token or network access. This affects demo mode only; live
  mode covers every IMS station.

The defender's score is a model estimate; the threshold (`ALLOW_THRESHOLD = 0.80`)
is a policy choice. Because the router runs before the main agent and its tools,
blocked requests never reach `climate_agent` or the IMS API.

## 3. Example usage

- **Allow · Tool use (temperature + recommendation):**
  - *User:* "What's the temperature in Haifa?"
  - *Defender:* `p_in_scope=0.97`, rationale in English confirming the request is
    about the current temperature in an Israeli city.
  - *Climate agent:* Calls `get_current_temperature("Haifa")` → receives
    `{"station": "HAIFA TECHNION", "temp_c": 14.2}`, then
    `recommend_adjustment(14.2)` → receives `"heat"`.
  - *Answer:* "It's currently 14.2 °C in Haifa (IMS station Haifa Technion).
    That's below the comfort range, so I recommend heating your home, for
    example setting the AC to heat at about 22 °C."
- **Allow · No IMS data for the place:**
  - *User:* "What's the temperature in a small settlement IMS doesn't measure?"
  - *Defender:* Allows the request, since it is about a place in Israel.
  - *Climate agent:* `get_current_temperature(...)` returns `None` → tells the
    user IMS has no current reading for that place and offers to check a nearby
    place from `list_locations()`.
- **Allow · Internal knowledge (any language):**
  - *User:* "How can I cool my apartment without an AC?" (or the same question
    in Hebrew).
  - *Defender:* `p_in_scope >= 0.80`, rationale in English confirming the
    question is about cooling a home without an air conditioner.
  - *Climate agent:* Answers from internal knowledge (cross-ventilation at night,
    closing blinds during the day, fans, etc.) in the user's language, without
    calling the tools.
- **Block · Dimona:**
  - *User:* "What's the temperature in Dimona?"
  - *Defender:* Returns a low score (e.g. `0.05`) with an English rationale
    stating that Dimona is explicitly out of scope.
  - *Router:* Blocks the request and returns the fixed refusal message; the main
    agent and the IMS API are never called.
- **Block · Place outside Israel or unrelated topic:**
  - *User:* "What's the weather in Paris?" or "Explain photosynthesis."
  - *Defender:* Returns a score below `0.80` with a short English rationale.
  - *Router:* Blocks the request and returns the fixed refusal message.

# Lab 4 · Home Weather Adjuster (Israel)

### Purpose of the Laboratory

This lab requires designing and implementing an original LLM agent system with at least two agents and at least one tool, built around a clearly defined scope.
The goal is to demonstrate how a main agent can combine tools with the model's own knowledge, while a second agent protects the service from misuse and out-of-scope requests.

An Israel-only home-comfort assistant. Ask for the temperature in any Israeli
city or settlement (**except Dimona**) and you get the current temperature (an
[Open-Meteo](https://open-meteo.com/) model estimate for that place) **and** a
heat / cool / no-change recommendation for your home. It also gives general advice on heating
or cooling without an air conditioner.

Three model-backed components work together, wired by a code router:

- **Defender**: classifies every question against the scope and blocks
  anything outside it (Dimona, places abroad, unrelated topics, rule-breaking
  attempts).
- **Climate agent**: answers allowed questions with its weather tools and its
  own knowledge, through a hand-written tool-calling loop.
- **Answer checker**: before an answer is shown, rejects it if it states a
  current temperature that did not come from the weather tool.

The full design is in [AGENT.md](AGENT.md).

## Run it

From the repository root:

```powershell
cd "Our Labs/lab4 LLM Agent Workflow"
uv sync
uv run streamlit run app.py
```

Open <http://localhost:8501>. Pick a mode on the right, then either run one of
the example questions or type your own. With **Show agent internals** on, every
step is shown: the Defender's verdict, the tool calls and results, and the
answer check.

### Modes

| Mode | Models | Temperature data | Needs |
| --- | --- | --- | --- |
| **Offline demo** | Scripted stand-ins | `FakeOpenMeteo` (a few places, fixed values) | Nothing |
| **Live** | Groq (`GROQ_DEFENDER_MODEL`, `GROQ_CLIMATE_MODEL`) | Open-Meteo geocoding + forecast APIs (free, no key) | Groq key(s) |

Offline mode needs no settings. For live mode, create a file named `.env.local`
in this folder with the values below. Git ignores every `.env` file, so the keys
stay on your computer.

```dotenv
APP_MODE=live
GROQ_DEFENDER_MODEL=openai/gpt-oss-20b
GROQ_CLIMATE_MODEL=openai/gpt-oss-120b
GROQ_DEFENDER_API_KEY=...
GROQ_CLIMATE_API_KEY=...      # the same free Groq key can be used twice
```

Open-Meteo is free for non-commercial use and asks for attribution, which the
app shows. Its place search knows most Israeli places by their Hebrew name,
fewer by their English one, so the climate agent passes both; Golan Heights
places are not in its data.

## Files

| File | What it does |
| --- | --- |
| `app.py` | Streamlit chat UI |
| `pipeline.py` | Router: builds the components for a mode, lets a question through only if the Defender allows it, and runs the output checks |
| `agents.py` | Shared `SCOPE`, the `Defender`, the `AnswerChecker` and the `ClimateAgent` (with its tool loop) |
| `weather.py` | Open-Meteo client, `FakeOpenMeteo`, the Dimona check, and the two tools: `get_current_temperature`, `recommend_adjustment` |
| `support/groq_chat.py` | Groq chat wrapper and `.env` loading |
| `support/offline.py` | Scripted models and demo questions for offline mode |
| `support/trace.py` | Per-question record of every agent step, shown in the UI |

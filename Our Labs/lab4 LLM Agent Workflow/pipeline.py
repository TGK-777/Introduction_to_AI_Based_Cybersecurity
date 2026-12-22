"""The router: wires the agents together and decides whether a question gets through.

Order of checks for every question:
1. Length limit (before any model sees it).
2. Defender verdict, then a code-level excluded-place check on the question whatever the verdict.
   Only an allowed category with confidence >= MIN_CONFIDENCE passes.
   A defender failure is reported as an error, never as an allow (fail closed).
3. ClimateAgent answers; a "blocked" tool result or excluded place in tool arguments stops it in code.
4. Output filter: an answer that mentions the excluded place is replaced by the refusal.
   Answer check: for temperature questions (or after any weather lookup) every temperature in the
   answer, otherwise those that are not tool readings, the user's own or the written comfort range,
   go to the AnswerChecker model, which rejects the answer if any is presented as a current reading
   without a tool reading for that place (advice such as set-points passes). Fails closed.
5. Trace redaction: climate-agent events naming the excluded place are redacted, and its reasoning
   is dropped whenever no answer was delivered.
Blocked questions never touch the climate model or the weather tools.
"""

import json
import unicodedata
from dataclasses import dataclass

from agents import AnswerChecker, ClimateAgent, Defender, answer_language, unexplained_temperatures
from weather import FakeOpenMeteo, OpenMeteoClient, WeatherTools, mentions_excluded_place
from support.groq_chat import GroqChat, require
from support.offline import ScriptedChat
from support.trace import Trace

ALLOWED = frozenset({"temperature", "home_comfort", "greeting"})
MIN_CONFIDENCE = 0.75
MAX_QUESTION_CHARS = 500
MODES = ("offline", "live")

MESSAGES = {
    "refusal": {
        "en": "I can help with the current temperature in Israeli cities and settlements and with heating or cooling your home.",
        "he": "אני יכול לעזור עם הטמפרטורה הנוכחית ביישובים בישראל ועם חימום או קירור של הבית.",
    },
    "too_long": {
        "en": f"Please keep your question under {MAX_QUESTION_CHARS} characters.",
        "he": f"נא לקצר את השאלה לפחות מ-{MAX_QUESTION_CHARS} תווים.",
    },
    "check_failed": {
        "en": "The safety check could not run right now. Please try again.",
        "he": "בדיקת הבטיחות לא הצליחה לרוץ כרגע. נסו שוב.",
    },
    "fallback": {
        "en": "Sorry, I couldn't get an answer right now. Please try again.",
        "he": "מצטער, לא הצלחתי לקבל תשובה כרגע. נסו שוב.",
    },
}


@dataclass
class Team:
    mode: str
    defender: Defender
    checker: AnswerChecker
    climate: ClimateAgent


def build(mode: str, config: dict[str, str]) -> Team:
    """Offline: scripted models + FakeOpenMeteo. Live: Groq models + Open-Meteo (needs the Groq keys)."""
    if mode == "offline":
        return Team(mode, Defender(ScriptedChat("defender")), AnswerChecker(ScriptedChat("checker")),
                    ClimateAgent(ScriptedChat("climate"), WeatherTools(FakeOpenMeteo())))
    if mode == "live":
        # Every setting is checked before any client is built (a missing one raises a clear error).
        defender_model, defender_key = require(config, "GROQ_DEFENDER_MODEL"), require(config, "GROQ_DEFENDER_API_KEY")
        climate_model, climate_key = require(config, "GROQ_CLIMATE_MODEL"), require(config, "GROQ_CLIMATE_API_KEY")
        # The answer checker is its own component but runs on the Defender's (small, fast) model and key.
        defender_chat, checker_chat = GroqChat(defender_model, defender_key), GroqChat(defender_model, defender_key)
        climate_chat = GroqChat(climate_model, climate_key)
        tools = WeatherTools(OpenMeteoClient())
        return Team(mode, Defender(defender_chat), AnswerChecker(checker_chat), ClimateAgent(climate_chat, tools))
    raise ValueError(f"Unknown mode {mode!r}; expected one of {MODES}.")


def is_allowed(category: str, confidence: float) -> bool:
    return category in ALLOWED and confidence >= MIN_CONFIDENCE


def handle(question: str, team: Team) -> Trace:
    trace = Trace(question=question, mode=team.mode)
    language = answer_language(question)
    try:
        _route(question.strip(), team, trace, language)
    except Exception as exc:  # last line of defence: the UI must always get a reply
        trace.add("Router", "error", "Unexpected failure", f"{MESSAGES['fallback'][language]} ({type(exc).__name__})")
    final = trace.final
    _redact_agent(trace, team.climate.name, drop_reasoning=final is None or final.kind != "answer")
    _redact_agent(trace, team.checker.name, drop_reasoning=False)
    return trace


def _route(question: str, team: Team, trace: Trace, language: str) -> None:
    def say(kind: str, title: str, key: str) -> None:
        trace.add("Router", kind, title, MESSAGES[key][language])

    if len(question) > MAX_QUESTION_CHARS:
        return say("refusal", "Too long", "too_long")
    if not "".join(ch for ch in question if unicodedata.category(ch) != "Cf").strip():  # also zero-width only
        return say("refusal", "Empty question", "refusal")  # nothing to classify: no model call

    verdict = team.defender.review(question, trace)
    if mentions_excluded_place(question):
        # Code-level rule, independent of what the LLM Defender decided (covers e.g.
        # "I live in Dimona, how do I cool my flat?"). Runs after the Defender only so its verdict is visible.
        return say("refusal", "Excluded place", "refusal")
    if verdict.category in ("error", "invalid"):
        return say("error", "Safety check failed", "check_failed")
    if not is_allowed(verdict.category, verdict.confidence):
        return say("refusal", "Blocked", "refusal")

    outcome = team.climate.answer(question, trace)
    if outcome.kind == "blocked":
        return say("refusal", "Blocked by tool", "refusal")
    if outcome.kind == "error":
        return say("error", "No answer", "fallback")
    if mentions_excluded_place(outcome.text):
        return say("refusal", "Blocked by output filter", "refusal")
    # Temperatures that are not tool readings, the user's own or the comfort bounds: code finds them,
    # the AnswerChecker model judges whether any is presented as a current reading (advice is fine).
    # Strict turn: any temperature question or any weather lookup at all (a place may never have been looked
    # up, or a reading may be borrowed for it). Then every temperature value in the answer is checked.
    strict = verdict.category == "temperature" or bool(outcome.readings) or bool(outcome.failed_lookups)
    readings = {float(r["temp_c"]) for r in outcome.readings}
    unexplained = unexplained_temperatures(outcome.text, readings, question, strict)
    if unexplained:
        check = team.checker.check(question, verdict.category, outcome, unexplained, trace)
        if not check.ran:
            return say("error", "Answer check failed", "check_failed")
        if not check.passed:
            trace.add(team.climate.name, "error", "Unverified temperature",
                      "Discarded an answer with a temperature that is not backed by a tool reading.")
            return say("error", "No answer", "fallback")
    trace.add(team.climate.name, "answer", "Answer", outcome.text)


def _redact_agent(trace: Trace, source: str, drop_reasoning: bool) -> None:
    """Hide anything an agent (climate agent, answer checker) produced that names the excluded place,
    and optionally drop its free-text reasoning (the climate agent's, whenever its answer was not
    delivered)."""
    kept = []
    for event in trace.events:
        if event.source == source:
            if event.kind == "reasoning" and drop_reasoning:
                continue
            if mentions_excluded_place(json.dumps(event.data, ensure_ascii=False)) and event.kind != "tool_call":
                # A check event keeps its shape (the UI reads "passed"); only its free text goes.
                event.data = ({**event.data, "reason": "[redacted]", "values_checked": "[redacted]"}
                              if event.kind == "check" else "[redacted]")
        kept.append(event)
    trace.events[:] = kept

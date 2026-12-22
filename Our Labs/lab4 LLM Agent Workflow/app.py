"""Streamlit front end for the Home Weather Adjuster.  Run:  uv run streamlit run app.py

Layout: questions and agent steps on the left, controls and the workflow diagram on the right.
Every step of a request (Defender verdict, tool calls, answer check, answers, refusals) is shown as its own
message from the component that produced it.
"""

import hashlib
import re

import streamlit as st

from pipeline import MIN_CONFIDENCE, Team, build, handle, is_allowed
from support.groq_chat import load_config
from support.offline import DEMO_PROMPTS
from support.trace import Event, Trace

AVATARS = {"Defender": "🛡️", "Router": "🚦", "Climate agent": "🌡️", "Answer checker": "🔎"}
MODE_LABELS = {"offline": "Offline demo · no API calls", "live": "Live · Groq + Open-Meteo"}
STEP_TITLES = {
    "reasoning": "💭 Model reasoning",
    "tool_call": "🔧 Tool call · {title}",
    "tool_result": "📥 Tool result · {title}",
}

PIPELINE_DOT = """
digraph pipeline {
    graph [rankdir=TB bgcolor=transparent nodesep=0.4]
    node  [shape=box style="rounded" fontname="Helvetica" fontsize=11]
    edge  [fontname="Helvetica" fontsize=10]
    question [label="Question"]
    defender [label="Defender"]
    router   [label="Router"]
    climate  [label="Climate agent"]
    weather  [label="Weather tools\n(Open-Meteo)"]
    checker  [label="Answer checker"]
    answer   [label="Answer"]
    refusal  [label="Refusal / error message"]
    question -> defender
    defender -> router  [label="verdict"]
    router   -> climate [label="allowed"]
    router   -> refusal [label="blocked / error"]
    climate  -> weather [dir=both]
    climate  -> router  [label="draft answer" style=dashed constraint=false]
    router   -> checker [label="temperatures to check"]
    router   -> answer  [label="nothing to check" style=dashed]
    checker  -> answer  [label="passed"]
    checker  -> refusal [label="invented / failed"]
}
"""
# Graphviz draws black lines by default; follow the theme's text colour instead.
DIAGRAM_CSS = """
<style>
.st-key-pipeline_diagram svg text { fill: currentColor; }
.st-key-pipeline_diagram svg .node path,
.st-key-pipeline_diagram svg .node polygon,
.st-key-pipeline_diagram svg .edge path { stroke: currentColor; }
.st-key-pipeline_diagram svg .edge polygon { fill: currentColor; stroke: currentColor; }
</style>
"""


@st.cache_resource(max_entries=4)
def _cached_team(mode: str, config_fingerprint: str, _config: dict[str, str]) -> Team:
    return build(mode, _config)


def get_team(mode: str) -> Team:
    """One shared team per mode and configuration (one Open-Meteo client and place cache for everyone).
    The fingerprint makes a changed .env.local take effect without restarting Streamlit."""
    config = load_config()
    fingerprint = hashlib.sha256(repr(sorted(config.items())).encode()).hexdigest()
    return _cached_team(mode, fingerprint, config)


def safe_markdown(text: str) -> str:
    """Model text is rendered as plain markdown (bold, lists): never as an image (no remote loads),
    LaTeX ($...$) or Streamlit colour/icon directives (:red[...], :material/...:)."""
    text = re.sub(r"\\*\$", r"\\$", str(text).replace("![", "["))  # "\$" too, or it would unescape
    return re.sub(r":(?=[a-z_/-]+[\[:])", "\\:", text)


def render_event(event: Event, internals: bool, overridden: bool) -> None:
    """One standalone message per step, from the component that produced it."""
    if event.kind in STEP_TITLES and not internals:
        return
    with st.chat_message(event.source, avatar=AVATARS.get(event.source, "⚙️")):
        st.caption(event.source)
        if event.kind == "verdict":
            verdict = event.data
            if is_allowed(verdict["category"], verdict["confidence"]):
                if overridden:  # the Defender allowed it, but a later code check stopped it
                    st.info("Allowed by the Defender · stopped later by the Router", icon="ℹ️")
                else:
                    st.success("Allowed", icon="✅")
            else:
                st.warning("Blocked", icon="🚫")
            if internals:
                st.json({**verdict, "min_confidence": MIN_CONFIDENCE})
        elif event.kind == "check":
            if event.data["passed"]:
                st.success("Answer check passed: no invented temperatures", icon="✅")
            elif event.data.get("ran") is False:
                st.warning("Answer check could not run, so the answer was not delivered", icon="⚠️")
            else:
                st.warning("Answer check failed: possible invented temperature", icon="🚫")
            if internals:
                st.json(event.data)
        elif event.kind in STEP_TITLES:
            with st.expander(STEP_TITLES[event.kind].format(title=event.title), expanded=True):
                if isinstance(event.data, (dict, list)):
                    st.json(event.data)
                else:
                    st.text(str(event.data))  # model free text: shown plain
        elif event.kind == "answer":
            st.markdown(safe_markdown(event.data))
        elif event.kind == "refusal":
            st.warning(event.data, icon="🚦")
        elif event.kind == "error":
            st.error(f"{event.title}: {event.data}")


def render_trace(trace: Trace, internals: bool) -> None:
    with st.chat_message("user"):
        st.text(trace.question)
        st.caption(MODE_LABELS[trace.mode])
    final = trace.final
    overridden = final is not None and final.source == "Router" and final.kind in ("refusal", "error")
    for event in trace.events:
        render_event(event, internals, overridden)


def main() -> None:
    st.set_page_config(page_title="Home Weather Adjuster · Israel", page_icon="🌡️", layout="wide")
    st.title("Home weather in Israel")
    config = load_config()
    history: list[Trace] = st.session_state.setdefault("history", [])
    left, right = st.columns([3, 2], gap="large")

    with right:
        modes = list(MODE_LABELS)
        mode = st.radio("Model mode", modes, index=modes.index("live" if config.get("APP_MODE") == "live" else "offline"),
                        format_func=MODE_LABELS.__getitem__, horizontal=True)
        if mode == "live":
            st.caption(f"Defender + answer checker · {config.get('GROQ_DEFENDER_MODEL', '?')}")
            st.caption(f"Climate agent · {config.get('GROQ_CLIMATE_MODEL', '?')}")
            st.caption("Temperatures: model estimates by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0)")
        # Internals (Defender details, model reasoning, tool calls) are on by default only offline.
        internals = st.toggle("Show agent internals", value=(mode == "offline"), key=f"internals_{mode}")
        demo_prompt = st.selectbox("Example question", DEMO_PROMPTS)
        run_demo = st.button("Run example")
        if st.button("Clear"):
            history.clear()
        with st.container(key="pipeline_diagram"):
            st.html(DIAGRAM_CSS)
            st.graphviz_chart(PIPELINE_DOT)

    with left:
        question = st.chat_input("Ask about the temperature in an Israeli city or settlement")
        if run_demo:
            question = demo_prompt
        if question:
            try:
                team = get_team(mode)
            except ValueError as exc:
                st.error(str(exc))
            else:
                with st.spinner("Running the agents…"):
                    history.append(handle(question, team))
        for trace in history:
            render_trace(trace, internals)


main()

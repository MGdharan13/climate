import json
import os
import re
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from src.analytics import _num, get_sql_analytics
from src.config import DATA_DIR
from src.pipeline import read_csv

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b")
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))


class AssistantState(TypedDict, total=False):
    question: str
    data_dir: str
    datasets: dict
    intent: str
    matched_city: str
    facts: str
    answer: str
    engine: str


def _load_datasets(state: AssistantState) -> AssistantState:
    base = Path(state.get("data_dir") or DATA_DIR)
    meta_file = base / "metadata" / "latest_run.json"
    metadata = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}

    datasets = {
        "metadata": metadata,
        "silver": read_csv(base / "silver" / "climate_clean"),
        "daily": read_csv(base / "gold" / "daily_city_climate"),
        "summary": read_csv(base / "gold" / "city_summary"),
        "scd": read_csv(base / "gold" / "dim_city_scd2"),
        "rejected": read_csv(base / "quarantine" / "rejected_records"),
    }
    return {"datasets": datasets}


def _classify_question(state: AssistantState) -> AssistantState:
    q = (state.get("question") or "").strip().lower()
    datasets = state.get("datasets") or {}
    summary = datasets.get("summary") or []
    silver = datasets.get("silver") or []

    if not summary and not silver:
        return {"intent": "no_data", "matched_city": ""}

    cities = sorted(
        {str(r.get("city", "")).strip() for r in (summary or silver) if r.get("city")},
        key=len,
        reverse=True,
    )
    matched_city = next((c for c in cities if re.search(rf"\b{re.escape(c.lower())}\b", q)), "")

    if any(k in q for k in ("reject", "quarantine", "invalid", "error", "validation", "quality", "failed")):
        intent = "quality"
    elif any(k in q for k in ("scd", "history", "band", "type 2")):
        intent = "scd"
    elif matched_city:
        intent = "city_detail"
    elif any(k in q for k in ("month", "trend", "monthly")):
        intent = "monthly"
    elif any(k in q for k in ("hot", "warm", "cold", "cool", "rain", "wet", "humid", "highest", "lowest", "top", "most", "least", "max", "min", "compare", "cities", "temp")):
        intent = "ranking"
    else:
        intent = "overview"

    return {"intent": intent, "matched_city": matched_city}


def _route_intent(state: AssistantState) -> str:
    return "no_data" if state.get("intent") == "no_data" else "compute_facts"


def _answer_no_data(state: AssistantState) -> AssistantState:
    return {
        "answer": "No cleaned dataset is available yet. Click 'Run Sample Data' or upload a CSV/JSON/Parquet file first, then ask your question.",
        "engine": "langgraph",
    }


def _compute_facts(state: AssistantState) -> AssistantState:
    intent = state.get("intent", "overview")
    q = (state.get("question") or "").lower()
    ds = state["datasets"]
    meta = ds["metadata"]
    silver = ds["silver"]
    daily = ds["daily"]
    summary = ds["summary"]
    scd = ds["scd"]
    rejected = ds["rejected"]

    if intent == "quality":
        if not rejected:
            facts = f"All {len(silver)} validated records passed quality checks with 0 rejected rows."
        else:
            counts = defaultdict(int)
            for row in rejected:
                counts[row.get("rejection_reason", "unknown")] += 1
            breakdown = ", ".join(f"{reason}: {cnt}" for reason, cnt in sorted(counts.items(), key=lambda x: -x[1]))
            bronze = meta.get("bronze_rows", len(silver) + len(rejected))
            facts = (
                f"Validation processed {bronze} bronze rows: {len(silver)} passed into Silver and "
                f"{len(rejected)} were quarantined. Rejection reasons: {breakdown}."
            )
    elif intent == "scd":
        if not scd:
            facts = "No SCD Type 2 history records are available yet."
        else:
            current = [r for r in scd if str(r.get("is_current", "")).lower() in ("true", "1", "yes")]
            rows = current or scd[-10:]
            parts = [f"{r.get('city')}: {r.get('climate_band')} ({r.get('mean_temperature_c')}°C)" for r in rows]
            facts = f"SCD Type 2 tracks {len(scd)} historical record(s). Current city bands: " + "; ".join(parts) + "."
    elif intent == "city_detail":
        city = state["matched_city"]
        summary_row = next((r for r in summary if str(r.get("city", "")).lower() == city.lower()), None)
        daily_rows = [r for r in daily if str(r.get("city", "")).lower() == city.lower()]
        if not summary_row:
            facts = f"No summary records were found for {city}."
        else:
            lines = [
                f"{summary_row.get('city')} (cleaned Gold summary): "
                f"mean temperature {summary_row.get('mean_temperature_c')}°C, "
                f"total rainfall {summary_row.get('total_rainfall_mm')} mm, "
                f"mean humidity {summary_row.get('mean_humidity_pct')}%, "
                f"across {summary_row.get('days_observed')} day(s) observed."
            ]
            if daily_rows:
                hottest = max(daily_rows, key=lambda r: _num(r.get("max_temperature_c"), -999))
                rainiest = max(daily_rows, key=lambda r: _num(r.get("total_rainfall_mm"), -1))
                lines.append(
                    f"Peak daily max temp: {hottest.get('max_temperature_c')}°C on {hottest.get('observation_date')}; "
                    f"rainiest day: {rainiest.get('total_rainfall_mm')} mm on {rainiest.get('observation_date')}."
                )
            facts = " ".join(lines)
    elif intent == "monthly":
        analytics = get_sql_analytics(silver, daily, summary, scd, rejected)
        monthly = analytics[2]["rows"] if len(analytics) > 2 else []
        if not monthly:
            facts = "No monthly trend data is available."
        else:
            sample = "; ".join(
                f"{r['city']} ({r['month']}): {r['monthly_avg_temp_c']}°C, {r['monthly_rainfall_mm']} mm"
                for r in monthly[:12]
            )
            facts = f"Monthly climate summary ({len(monthly)} city-month entries): {sample}."
    elif intent == "ranking":
        if any(k in q for k in ("rain", "wet")):
            by_rain = sorted(summary, key=lambda r: _num(r.get("total_rainfall_mm")), reverse=True)
            top_city = by_rain[0]
            top_day = max(daily, key=lambda r: _num(r.get("total_rainfall_mm"))) if daily else None
            facts = f"Wettest city overall: {top_city['city']} ({top_city['total_rainfall_mm']} mm total rainfall)."
            if top_day:
                facts += f" Rainiest single day: {top_day['city']} on {top_day['observation_date']} with {top_day['total_rainfall_mm']} mm."
        elif "humid" in q:
            by_hum = sorted(summary, key=lambda r: _num(r.get("mean_humidity_pct")), reverse=True)
            facts = (
                f"Most humid city: {by_hum[0]['city']} ({by_hum[0]['mean_humidity_pct']}% mean humidity). "
                f"Least humid: {by_hum[-1]['city']} ({by_hum[-1]['mean_humidity_pct']}%)."
            )
        elif any(k in q for k in ("cold", "cool", "low", "min")):
            by_temp = sorted(summary, key=lambda r: _num(r.get("mean_temperature_c")))
            facts = f"Coolest city by mean temperature: {by_temp[0]['city']} ({by_temp[0]['mean_temperature_c']}°C)."
        else:
            by_temp = sorted(summary, key=lambda r: _num(r.get("mean_temperature_c")), reverse=True)
            top = by_temp[0]
            limit = 10 if any(k in q for k in ("all", "rank", "compare", "list")) else 5
            ranking = ", ".join(f"{r['city']} ({r['mean_temperature_c']}°C)" for r in by_temp[:limit])
            facts = f"Hottest city: {top['city']} ({top['mean_temperature_c']}°C mean temperature). Top {min(limit, len(by_temp))}: {ranking}."
    else:
        cities = ", ".join(str(r.get("city")) for r in summary)
        facts = (
            f"Cleaned dataset summary (last input: {meta.get('input_file', 'unknown')}): "
            f"{len(silver)} valid Silver rows, {len(rejected)} rejected rows, {len(summary)} cities ({cities})."
        )

    return {"facts": facts}


def _call_ollama(question: str, facts: str, datasets: dict) -> str:
    """Query local Ollama model with compact grounded dataset context."""
    summary = datasets.get("summary") or []
    context = {
        "input_file": (datasets.get("metadata") or {}).get("input_file"),
        "silver_rows_count": len(datasets.get("silver") or []),
        "rejected_rows_count": len(datasets.get("rejected") or []),
        "cities_count": len(summary),
        "top_5_hottest": sorted(summary, key=lambda r: _num(r.get("mean_temperature_c")), reverse=True)[:5],
        "computed_facts": facts,
    }
    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"num_predict": 300},
        "messages": [
            {
                "role": "system",
                "content": (
                    "/no_think You are a concise Climate Data Lakehouse assistant. "
                    "Answer the user's question directly in 1 to 3 sentences using ONLY computed_facts and the provided summary. "
                    "Do not include step-by-step reasoning."
                ),
            },
            {
                "role": "user",
                "content": f"Context:\n{json.dumps(context, ensure_ascii=False)}\n\nQuestion: {question}\n/no_think",
            },
        ],
    }
    req = urllib.request.Request(
        f"{OLLAMA_BASE_URL.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = ((data.get("message") or {}).get("content") or "").strip()
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    if not content:
        raise ValueError("Empty response from Ollama")
    return content


def _ollama_answer(state: AssistantState) -> AssistantState:
    facts = state.get("facts", "")
    question = state.get("question", "")
    datasets = state.get("datasets") or {}
    try:
        reply = _call_ollama(question, facts, datasets)
        return {"answer": reply, "engine": f"langgraph + ollama ({OLLAMA_MODEL})"}
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError):
        return {"answer": facts, "engine": "langgraph (fallback)"}


def build_assistant_graph():
    builder = StateGraph(AssistantState)
    builder.add_node("load_data", _load_datasets)
    builder.add_node("classify", _classify_question)
    builder.add_node("no_data", _answer_no_data)
    builder.add_node("compute_facts", _compute_facts)
    builder.add_node("ollama_answer", _ollama_answer)

    builder.add_edge(START, "load_data")
    builder.add_edge("load_data", "classify")
    builder.add_conditional_edges(
        "classify",
        _route_intent,
        {
            "no_data": "no_data",
            "compute_facts": "compute_facts",
        },
    )
    builder.add_edge("no_data", END)
    builder.add_edge("compute_facts", "ollama_answer")
    builder.add_edge("ollama_answer", END)

    return builder.compile()


_GRAPH = None


def ask_dataset_assistant(question: str, data_dir: Path | str | None = None) -> dict:
    """Answer a natural-language question about the cleaned datasets using LangGraph + Ollama."""
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_assistant_graph()

    cleaned_q = (question or "").strip()
    if not cleaned_q:
        return {"answer": "Please enter a question about the cleaned datasets.", "intent": "empty", "engine": "langgraph"}

    result = _GRAPH.invoke({"question": cleaned_q, "data_dir": str(data_dir or DATA_DIR)})
    return {
        "answer": result.get("answer", "Unable to answer that question."),
        "intent": result.get("intent", "overview"),
        "engine": result.get("engine", "langgraph"),
    }

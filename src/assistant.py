import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from src.analytics import _num, get_sql_analytics
from src.cache import get_cached_answer, invalidate_all_caches, set_cached_answer
from src.db import execute_readonly_sql, get_snowflake_data_version, load_datasets_from_snowflake
from src.ollama_nlu import VALID_INTENTS, clarify_user_question, generate_grounded_answer

METRIC_COLUMN_MAP = {
    "temperature": ("mean_temperature_c", "°C", "mean temperature"),
    "rainfall": ("total_rainfall_mm", "mm", "total rainfall"),
    "humidity": ("mean_humidity_pct", "%", "mean humidity"),
}


def invalidate_assistant_cache() -> None:
    """Clear cached Q&A responses in Redis and memory."""
    invalidate_all_caches()


class AssistantState(TypedDict, total=False):
    question: str
    data_source: str
    data_version: str
    db_error: str
    datasets: dict
    intent: str
    city: str
    metric: str
    operation: str
    filters: dict
    sql: str
    sql_rows: list[dict]
    nlu_source: str
    facts: str
    answer: str
    engine: str
    timings: dict


def _load_datasets(state: AssistantState) -> AssistantState:
    t0 = time.perf_counter()
    timings = dict(state.get("timings") or {})
    try:
        db_datasets = load_datasets_from_snowflake(include_daily=False)
        timings["context_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "datasets": db_datasets,
            "data_source": "snowflake",
            "data_version": str(db_datasets.get("data_version", "0:0")),
            "db_error": "",
            "timings": timings,
        }
    except Exception as exc:
        timings["context_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        empty = {
            "data_version": "0:0",
            "metadata": {},
            "silver": [],
            "silver_count": 0,
            "daily": [],
            "summary": [],
            "scd": [],
            "rejected": [],
        }
        return {
            "datasets": empty,
            "data_source": "snowflake",
            "data_version": "0:0",
            "db_error": str(exc),
            "timings": timings,
        }


def _understand_question(state: AssistantState) -> AssistantState:
    """Use Ollama NLU to extract intent, city, metric, operation, filters, and SQL."""
    t0 = time.perf_counter()
    timings = dict(state.get("timings") or {})
    datasets = state.get("datasets") or {}
    summary = datasets.get("summary") or []
    silver_count = datasets.get("silver_count", len(datasets.get("silver") or []))

    if not summary and silver_count == 0:
        timings["llm_nlu_ms"] = 0.0
        return {
            "intent": "no_data",
            "city": "",
            "metric": "all",
            "operation": "detail",
            "filters": {},
            "sql": "",
            "nlu_source": "none",
            "timings": timings,
        }

    cities = sorted({str(r.get("city", "")).strip() for r in summary if r.get("city")})
    nlu = clarify_user_question((state.get("question") or "").strip(), cities)
    timings["llm_nlu_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    nlu["timings"] = timings
    return nlu


def _route_intent(state: AssistantState) -> str:
    intent = state.get("intent", "overview")
    if intent == "no_data":
        return "no_data"
    if intent == "city_detail" and not state.get("city"):
        return "ranking"
    if state.get("city") and intent in ("ranking", "overview"):
        return "city_detail"
    sql_lower = (state.get("sql") or "").lower()
    if intent == "overview" and ("gold_dim_city_scd2" in sql_lower or "climate_band" in sql_lower):
        return "scd"
    return intent if intent in VALID_INTENTS else "overview"


def _answer_no_data(state: AssistantState) -> AssistantState:
    err = state.get("db_error")
    timings = dict(state.get("timings") or {})
    timings.setdefault("sql_ms", 0.0)
    timings.setdefault("llm_answer_ms", 0.0)
    if err:
        return {
            "answer": f"Unable to load cleaned datasets from Snowflake DB ({err}).",
            "engine": "langgraph",
            "timings": timings,
        }
    return {
        "answer": "No cleaned dataset is available in Snowflake DB yet. Run the pipeline first, then ask your question.",
        "engine": "langgraph",
        "timings": timings,
    }


def _try_generated_sql(sql: str) -> tuple[bool, list[dict]]:
    if not sql:
        return False, []
    try:
        return True, execute_readonly_sql(sql)
    except Exception:
        return False, []


def _run_with_sql_and_fallback(state: AssistantState, fallback_fn) -> AssistantState:
    """Execute LLM-generated SQL and fallback Gold analytics in parallel, measuring sql_ms."""
    t0 = time.perf_counter()
    timings = dict(state.get("timings") or {})
    sql = state.get("sql", "")
    city = (state.get("city") or "").strip()
    if city and sql and city.lower() not in sql.lower():
        sql = ""

    if sql:
        with ThreadPoolExecutor(max_workers=2) as pool:
            sql_fut = pool.submit(_try_generated_sql, sql)
            fb_fut = pool.submit(fallback_fn, state)
            sql_ok, sql_rows = sql_fut.result()
            fb_res = fb_fut.result()
    else:
        sql_ok, sql_rows = False, []
        fb_res = fallback_fn(state)

    timings["sql_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    has_non_null = any(v is not None for row in sql_rows for v in row.values())
    if sql_rows and has_non_null:
        facts = f"SQL query result ({len(sql_rows)} row(s)): {json.dumps(sql_rows[:10], default=str)}"
    elif sql_ok and not sql_rows:
        sql_rows = []
        facts = "No matching records were found in Snowflake Gold layer (0 rows matched)."
    else:
        sql_rows = []
        facts = fb_res.get("facts", "")
    return {"facts": facts, "sql_rows": sql_rows, "timings": timings}


def _city_fallback(state: AssistantState) -> dict:
    city = state.get("city") or ""
    metric = state.get("metric", "all")
    filters = state.get("filters") or {}
    ds = state["datasets"]
    summary = ds["summary"]

    summary_row = next((r for r in summary if str(r.get("city", "")).lower() == city.lower()), None)
    if not summary_row:
        return {"facts": f"No Gold summary records were found for '{city}'."}

    parts = []
    if metric in ("temperature", "all"):
        parts.append(f"mean temperature {summary_row.get('mean_temperature_c')}°C")
    if metric in ("rainfall", "all"):
        parts.append(f"total rainfall {summary_row.get('total_rainfall_mm')} mm")
    if metric in ("humidity", "all"):
        parts.append(f"mean humidity {summary_row.get('mean_humidity_pct')}%")

    line = (
        f"{summary_row.get('city')} (Gold summary across {summary_row.get('days_observed')} day(s)): "
        + ", ".join(parts)
        + "."
    )

    if filters.get("date"):
        try:
            daily_rows = execute_readonly_sql(
                f"SELECT city, observation_date, avg_temperature_c, min_temperature_c, max_temperature_c, "
                f"total_rainfall_mm, avg_humidity_pct FROM gold_daily_climate "
                f"WHERE LOWER(city) = '{city.lower().replace(chr(39), '')}' "
                f"AND observation_date = '{str(filters['date']).replace(chr(39), '')}' LIMIT 5"
            )
            if daily_rows:
                d = daily_rows[0]
                line += (
                    f" On {d['observation_date']}: avg {d.get('avg_temperature_c')}°C "
                    f"(min {d.get('min_temperature_c')}°C, max {d.get('max_temperature_c')}°C), "
                    f"rainfall {d.get('total_rainfall_mm')} mm."
                )
        except Exception:
            pass
    elif state.get("operation") in ("max", "min", "trend") or filters.get("month"):
        try:
            safe_city = city.lower().replace("'", "")
            month_filter = (
                f" AND TO_CHAR(observation_date, 'YYYY-MM') = '{str(filters['month']).replace(chr(39), '')}'"
                if filters.get("month")
                else ""
            )
            monthly_rows = execute_readonly_sql(
                f"SELECT TO_CHAR(observation_date, 'YYYY-MM') AS month, "
                f"MAX(max_temperature_c) AS max_temp_c, MIN(min_temperature_c) AS min_temp_c, "
                f"ROUND(SUM(total_rainfall_mm), 2) AS total_rainfall_mm "
                f"FROM gold_daily_climate WHERE LOWER(city) = '{safe_city}'{month_filter} "
                f"GROUP BY month ORDER BY month LIMIT 12"
            )
            if monthly_rows:
                m_parts = [
                    f"{r['month']}: max {r['max_temp_c']}°C, min {r['min_temp_c']}°C, rain {r['total_rainfall_mm']} mm"
                    for r in monthly_rows
                ]
                line += " Monthly breakdown: " + "; ".join(m_parts) + "."
        except Exception:
            pass
    return {"facts": line}


def _ranking_fallback(state: AssistantState) -> dict:
    metric = state.get("metric", "temperature")
    if metric not in METRIC_COLUMN_MAP:
        metric = "temperature"
    col, unit, label = METRIC_COLUMN_MAP[metric]
    ascending = state.get("operation", "max") == "min"
    filters = state.get("filters") or {}
    try:
        limit = max(1, min(int(filters.get("limit") or 5), 15))
    except (TypeError, ValueError):
        limit = 5

    summary = state["datasets"]["summary"]
    ordered = sorted(summary, key=lambda r: _num(r.get(col)), reverse=not ascending)
    if not ordered:
        return {"facts": "No Gold city summary rows are available."}

    top = ordered[0]
    direction = "lowest" if ascending else "highest"
    facts = f"City with {direction} {label}: {top['city']} ({top[col]} {unit})."
    if limit > 1 and len(ordered) > 1:
        top_list = ", ".join(f"{r['city']} ({r[col]} {unit})" for r in ordered[:limit])
        facts += f" Top {min(limit, len(ordered))}: {top_list}."
    return {"facts": facts}


def _monthly_fallback(state: AssistantState) -> dict:
    ds = state["datasets"]
    city = state.get("city") or ""
    filters = state.get("filters") or {}
    daily = ds["daily"]
    if not daily:
        try:
            where = f"WHERE LOWER(city) = '{city.lower().replace(chr(39), '')}'" if city else ""
            daily = execute_readonly_sql(
                f"SELECT city, observation_date, avg_temperature_c, total_rainfall_mm "
                f"FROM gold_daily_climate {where} LIMIT 500"
            )
        except Exception:
            daily = []

    analytics = get_sql_analytics(ds["silver"], daily, ds["summary"], ds["scd"], ds["rejected"])
    monthly = analytics[2]["rows"] if len(analytics) > 2 else []
    if city:
        monthly = [r for r in monthly if str(r.get("city", "")).lower() == city.lower()]
    if filters.get("month"):
        monthly = [r for r in monthly if str(r.get("month", "")) == str(filters["month"])]
    if not monthly:
        return {"facts": "No matching monthly trend data is available in Gold."}

    sample = "; ".join(
        f"{r['city']} ({r['month']}): {r['monthly_avg_temp_c']}°C, {r['monthly_rainfall_mm']} mm"
        for r in monthly[:12]
    )
    return {"facts": f"Monthly Gold climate summary ({len(monthly)} entries): {sample}."}


def _scd_fallback(state: AssistantState) -> dict:
    scd = state["datasets"]["scd"]
    city = state.get("city") or ""
    filters = state.get("filters") or {}
    if not scd:
        return {"facts": "No SCD Type 2 history records are available in Gold."}

    rows = scd
    if city:
        rows = [r for r in rows if str(r.get("city", "")).lower() == city.lower()]
    if filters.get("climate_band"):
        band = str(filters["climate_band"]).lower()
        rows = [r for r in rows if str(r.get("climate_band", "")).lower() == band]

    city_bands = defaultdict(set)
    for r in rows:
        if r.get("city") and r.get("climate_band"):
            city_bands[str(r["city"])].add(str(r["climate_band"]))
    changed = [f"{c} ({', '.join(sorted(bands))})" for c, bands in city_bands.items() if len(bands) > 1]

    current = [r for r in rows if str(r.get("is_current", "")).lower() in ("true", "1", "yes")]
    display = (current or rows)[:12]
    parts = [f"{r.get('city')}: {r.get('climate_band')} ({r.get('mean_temperature_c')}°C)" for r in display]
    changed_text = f" Cities with band changes ({len(changed)}): {', '.join(changed)}." if changed else ""
    return {"facts": f"SCD Type 2 tracks {len(scd)} total record(s).{changed_text} Current/matching bands: " + "; ".join(parts) + "."}


def _quality_fallback(state: AssistantState) -> dict:
    ds = state["datasets"]
    meta = ds["metadata"]
    silver_count = ds.get("silver_count", len(ds["silver"]))
    rejected = ds["rejected"]
    if not rejected:
        return {"facts": f"All {silver_count} validated records passed quality checks with 0 rejected rows."}

    counts = defaultdict(int)
    for row in rejected:
        counts[row.get("rejection_reason", "unknown")] += 1
    breakdown = ", ".join(f"{reason}: {cnt}" for reason, cnt in sorted(counts.items(), key=lambda x: -x[1]))
    bronze = meta.get("bronze_rows", silver_count + len(rejected))
    return {
        "facts": (
            f"Validation processed {bronze} bronze rows: {silver_count} passed into Silver and "
            f"{len(rejected)} were quarantined. Rejection reasons: {breakdown}."
        )
    }


def _overview_fallback(state: AssistantState) -> dict:
    ds = state["datasets"]
    meta = ds["metadata"]
    summary = ds["summary"]
    silver_count = ds.get("silver_count", len(ds["silver"]))
    rejected = ds["rejected"]
    cities = ", ".join(str(r.get("city")) for r in summary[:10])
    extra = f" (+{len(summary) - 10} more)" if len(summary) > 10 else ""
    return {
        "facts": (
            f"Gold & Silver overview (source: {state.get('data_source', 'snowflake')}, input: {meta.get('input_file', 'unknown')}): "
            f"{silver_count} valid Silver rows, {len(rejected)} rejected rows, {len(summary)} cities ({cities}{extra})."
        )
    }


def _analytics_city(state: AssistantState) -> AssistantState:
    return _run_with_sql_and_fallback(state, _city_fallback)


def _analytics_ranking(state: AssistantState) -> AssistantState:
    return _run_with_sql_and_fallback(state, _ranking_fallback)


def _analytics_monthly(state: AssistantState) -> AssistantState:
    return _run_with_sql_and_fallback(state, _monthly_fallback)


def _analytics_scd(state: AssistantState) -> AssistantState:
    return _run_with_sql_and_fallback(state, _scd_fallback)


def _analytics_quality(state: AssistantState) -> AssistantState:
    return _run_with_sql_and_fallback(state, _quality_fallback)


def _analytics_overview(state: AssistantState) -> AssistantState:
    return _run_with_sql_and_fallback(state, _overview_fallback)


def _format_answer(state: AssistantState) -> AssistantState:
    t0 = time.perf_counter()
    timings = dict(state.get("timings") or {})
    structured_result = {
        "intent": state.get("intent"),
        "city": state.get("city"),
        "metric": state.get("metric"),
        "operation": state.get("operation"),
        "filters": state.get("filters"),
        "sql_rows": state.get("sql_rows") or [],
        "gold_result": state.get("facts", ""),
    }
    answer, engine = generate_grounded_answer(
        state.get("question", ""),
        structured_result,
        state.get("nlu_source", "fallback"),
    )
    timings["llm_answer_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return {"answer": answer, "engine": engine, "timings": timings}


def build_assistant_graph():
    builder = StateGraph(AssistantState)
    builder.add_node("load_data", _load_datasets)
    builder.add_node("understand_question", _understand_question)
    builder.add_node("no_data", _answer_no_data)
    builder.add_node("city_detail", _analytics_city)
    builder.add_node("ranking", _analytics_ranking)
    builder.add_node("monthly", _analytics_monthly)
    builder.add_node("scd", _analytics_scd)
    builder.add_node("quality", _analytics_quality)
    builder.add_node("overview", _analytics_overview)
    builder.add_node("format_answer", _format_answer)

    builder.add_edge(START, "load_data")
    builder.add_edge("load_data", "understand_question")
    builder.add_conditional_edges(
        "understand_question",
        _route_intent,
        {
            "no_data": "no_data",
            "city_detail": "city_detail",
            "ranking": "ranking",
            "monthly": "monthly",
            "scd": "scd",
            "quality": "quality",
            "overview": "overview",
        },
    )
    builder.add_edge("no_data", END)
    for node in ("city_detail", "ranking", "monthly", "scd", "quality", "overview"):
        builder.add_edge(node, "format_answer")
    builder.add_edge("format_answer", END)

    return builder.compile()


_GRAPH = None


def ask_dataset_assistant(question: str) -> dict:
    """Answer a natural-language question about Snowflake Gold datasets with caching and stage telemetry."""
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_assistant_graph()

    t_total = time.perf_counter()
    cleaned_q = (question or "").strip()
    if not cleaned_q:
        return {
            "answer": "Please enter a question about the cleaned datasets.",
            "intent": "empty",
            "engine": "langgraph",
            "cache_status": "miss",
            "cache_backend": "memory",
            "timings": {"total_ms": 0.0},
        }

    try:
        current_version = get_snowflake_data_version()
    except Exception:
        current_version = "0:0"

    cached, backend = get_cached_answer(cleaned_q, current_version)
    if cached is not None:
        hit_payload = dict(cached)
        hit_payload["cache_status"] = "hit"
        hit_payload["cache_backend"] = backend
        hit_payload["timings"] = {
            **cached.get("timings", {}),
            "total_ms": round((time.perf_counter() - t_total) * 1000, 2),
        }
        return hit_payload

    result = _GRAPH.invoke({"question": cleaned_q})
    timings = dict(result.get("timings") or {})
    timings["total_ms"] = round((time.perf_counter() - t_total) * 1000, 2)

    response = {
        "answer": result.get("answer", "Unable to answer that question."),
        "intent": result.get("intent", "overview"),
        "city": result.get("city", ""),
        "metric": result.get("metric", "all"),
        "operation": result.get("operation", "detail"),
        "filters": result.get("filters", {}),
        "sql": result.get("sql", ""),
        "data_source": result.get("data_source", "snowflake"),
        "engine": result.get("engine", "langgraph"),
        "cache_status": "miss",
        "cache_backend": backend,
        "timings": timings,
    }

    if result.get("intent") != "no_data":
        response["cache_backend"] = set_cached_answer(cleaned_q, current_version, response)

    return response

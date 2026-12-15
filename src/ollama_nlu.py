import json
import os
import re
import urllib.error
import urllib.request

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b")
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))

VALID_INTENTS = {"city_detail", "ranking", "monthly", "scd", "quality", "overview"}

SCHEMA_COMPACT = (
    "Tables: "
    "gold_city_summary(city, mean_temperature_c, total_rainfall_mm, mean_humidity_pct, days_observed); "
    "gold_daily_climate(city, observation_date, avg_temperature_c, min_temperature_c, max_temperature_c, total_rainfall_mm, avg_humidity_pct, observation_count); "
    "gold_dim_city_scd2(city, climate_band, mean_temperature_c, total_rainfall_mm, effective_from, effective_to, is_current); "
    "quarantine_rejected(city, observation_date, temperature_c, rainfall_mm, humidity_pct, rejection_reason); "
    "silver_climate(city, observation_date, temperature_c, rainfall_mm, humidity_pct); "
    "bronze_user_uploads(upload_id, file_name, file_type, upload_status, upload_time, record_count)."
)


def ollama_chat(messages: list[dict], *, json_mode: bool = False, num_predict: int = 220) -> str:
    """Call the local Ollama /api/chat endpoint and return the assistant message content."""
    payload: dict = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {"temperature": 0, "num_predict": num_predict},
        "messages": messages,
    }
    if json_mode:
        payload["format"] = "json"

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


def clarify_user_question(question: str, available_cities: list[str]) -> dict:
    """Use Ollama LLM to extract intent, city, metric, operation, filters, and a Snowflake SELECT SQL query."""
    city_lookup = {c.lower(): c for c in available_cities}
    cities_str = ", ".join(available_cities[:60])
    system_prompt = (
        "/no_think Output compact JSON only with keys intent, city, metric, operation, filters, sql. "
        "intent must be one of: city_detail (specific city), ranking (compare/top/bottom cities), "
        "monthly (monthly trends), scd (climate_band, band changes over time, or SCD2), "
        "quality (rejected/quarantine/validation), overview (general dataset summary). "
        "city: exact name from Cities or ''. metric: temperature|rainfall|humidity|all. "
        "operation: max|min|avg|sum|count|rank|detail|trend. filters: {limit:5}. "
        "sql: valid Snowflake SELECT query (LIMIT<=10, no placeholders); "
        "if city is named, include WHERE LOWER(city)=LOWER('<city>'); "
        "when asked which date or city had a max/min value, SELECT observation_date or city with ORDER BY ... DESC/ASC LIMIT 1. "
        f"{SCHEMA_COMPACT}"
    )
    user_prompt = f"Cities: {cities_str}\nQuestion: {question}\n/no_think"

    try:
        raw = ollama_chat(
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            json_mode=True,
            num_predict=450,
        )
        parsed = json.loads(raw)
        intent = str(parsed.get("intent", "overview")).strip().lower()
        if intent not in VALID_INTENTS:
            intent = "overview"

        raw_city = str(parsed.get("city", "") or "").strip()
        city = city_lookup.get(raw_city.lower(), "")

        metric = str(parsed.get("metric", "all") or "all").strip().lower()
        if metric not in ("temperature", "rainfall", "humidity", "all"):
            metric = "all"

        operation = str(parsed.get("operation", "detail") or "detail").strip().lower()
        if "|" in operation:
            operation = "detail"
        filters = parsed.get("filters") if isinstance(parsed.get("filters"), dict) else {}
        sql = str(parsed.get("sql", "") or "").strip()
        if "..." in sql:
            sql = ""

        return {
            "intent": intent,
            "city": city,
            "metric": metric,
            "operation": operation,
            "filters": filters,
            "sql": sql,
            "nlu_source": "ollama",
        }
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, OSError):
        return {
            "intent": "overview",
            "city": "",
            "metric": "all",
            "operation": "detail",
            "filters": {},
            "sql": "",
            "nlu_source": "fallback",
        }


def _fmt_val(val):
    return round(val, 2) if isinstance(val, float) else val


def _format_sql_rows_answer(question: str, structured_result: dict) -> str:
    """Format SQL result rows into a clear, readable sentence without an extra LLM round-trip."""
    sql_rows = structured_result.get("sql_rows") or []
    if not sql_rows:
        return structured_result.get("gold_result", "")

    if len(sql_rows) == 1:
        row = sql_rows[0]
        details = ", ".join(f"{k.replace('_', ' ')}: {_fmt_val(v)}" for k, v in row.items())
        return f"Result from Snowflake Gold layer — {details}."

    lines = []
    for idx, row in enumerate(sql_rows[:10], start=1):
        details = ", ".join(f"{k.replace('_', ' ')}: {_fmt_val(v)}" for k, v in row.items())
        lines.append(f"{idx}. {details}")
    return f"Top {min(len(sql_rows), 10)} result(s) from Snowflake Gold layer: " + "; ".join(lines) + "."


def generate_grounded_answer(question: str, structured_result: dict, nlu_source: str) -> tuple[str, str]:
    """Return a concise grounded answer, skipping the redundant 2nd LLM call by default."""
    gold_result = structured_result.get("gold_result", "")
    if nlu_source != "ollama":
        return gold_result, "langgraph (fallback)"

    if os.getenv("OLLAMA_FORMAT_ANSWER", "").lower() not in ("1", "true", "yes"):
        return _format_sql_rows_answer(question, structured_result), f"langgraph + ollama ({OLLAMA_MODEL})"

    compact_payload = {
        "gold_result": gold_result,
        "sql_rows": (structured_result.get("sql_rows") or [])[:5],
    }
    try:
        reply = ollama_chat(
            [
                {
                    "role": "system",
                    "content": (
                        "/no_think Answer concisely in 1-2 sentences using ONLY gold_result and sql_rows. "
                        "Include exact numbers."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Data:\n{json.dumps(compact_payload, ensure_ascii=False)}\nQ: {question}\n/no_think",
                },
            ],
            json_mode=False,
            num_predict=120,
        )
        return reply, f"langgraph + ollama ({OLLAMA_MODEL})"
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, OSError):
        return gold_result, "langgraph (fallback)"

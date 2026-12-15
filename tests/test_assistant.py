import json
import urllib.error

import pytest

from src import assistant, cache, ollama_nlu
from src.assistant import ask_dataset_assistant, invalidate_assistant_cache
from src.db import validate_readonly_sql


def _fake_db_datasets(version="1:1"):
    return {
        "data_version": version,
        "metadata": {"input_file": "sample.csv", "bronze_rows": 3},
        "silver": [],
        "silver_count": 2,
        "daily": [
            {
                "city": "Chennai",
                "observation_date": "2026-01-01",
                "avg_temperature_c": 32.0,
                "min_temperature_c": 32.0,
                "max_temperature_c": 32.0,
                "total_rainfall_mm": 5.0,
                "avg_humidity_pct": 70.0,
                "observation_count": 1,
            },
            {
                "city": "Bengaluru",
                "observation_date": "2026-01-01",
                "avg_temperature_c": 25.0,
                "min_temperature_c": 25.0,
                "max_temperature_c": 25.0,
                "total_rainfall_mm": 12.0,
                "avg_humidity_pct": 65.0,
                "observation_count": 1,
            },
        ],
        "summary": [
            {"city": "Chennai", "mean_temperature_c": 32.0, "total_rainfall_mm": 5.0, "mean_humidity_pct": 70.0, "days_observed": 1},
            {"city": "Bengaluru", "mean_temperature_c": 25.0, "total_rainfall_mm": 12.0, "mean_humidity_pct": 65.0, "days_observed": 1},
        ],
        "scd": [{"city": "Chennai", "climate_band": "Hot", "mean_temperature_c": 32.0, "is_current": "True"}],
        "rejected": [{"city": "", "rejection_reason": "missing_city"}],
    }


def test_assistant_llm_nlu_sql_timings_and_cache(monkeypatch):
    invalidate_assistant_cache()
    version_state = {"ver": "1:1"}
    monkeypatch.setattr(assistant, "get_snowflake_data_version", lambda: version_state["ver"])
    monkeypatch.setattr(assistant, "load_datasets_from_snowflake", lambda include_daily=False: _fake_db_datasets(version_state["ver"]))
    monkeypatch.setattr(
        assistant,
        "execute_readonly_sql",
        lambda sql: [{"city": "Chennai", "mean_temperature_c": 32.0}],
    )

    llm_calls = {"count": 0}

    def fake_ollama_chat(messages, *, json_mode=False, num_predict=220):
        llm_calls["count"] += 1
        user_msg = messages[-1]["content"]
        if json_mode:
            return json.dumps({
                "intent": "ranking",
                "city": "",
                "metric": "temperature",
                "operation": "max",
                "filters": {"limit": 1},
                "sql": "SELECT city, mean_temperature_c FROM gold_city_summary ORDER BY mean_temperature_c DESC LIMIT 1",
            })
        return "Chennai is hottest (32.0°C)."

    monkeypatch.setattr(ollama_nlu, "ollama_chat", fake_ollama_chat)

    res1 = ask_dataset_assistant("Which city is hottest?")
    assert res1["cache_status"] == "miss"
    assert res1["data_source"] == "snowflake"
    assert res1["engine"].startswith("langgraph + ollama")
    assert "Chennai" in res1["answer"]
    for key in ("context_ms", "llm_nlu_ms", "sql_ms", "llm_answer_ms", "total_ms"):
        assert key in res1["timings"]
    calls_after_first = llm_calls["count"]

    # Repeated question should hit cache with 0 new LLM calls
    res2 = ask_dataset_assistant("Which city is hottest?")
    assert res2["cache_status"] == "hit"
    assert llm_calls["count"] == calls_after_first

    # Data version change should invalidate cache
    version_state["ver"] = "2:2"
    res3 = ask_dataset_assistant("Which city is hottest?")
    assert res3["cache_status"] == "miss"
    assert llm_calls["count"] > calls_after_first


def test_validate_readonly_sql_safety():
    assert validate_readonly_sql("SELECT city FROM gold_city_summary").endswith("LIMIT 25")
    with pytest.raises(ValueError):
        validate_readonly_sql("DROP TABLE gold_city_summary")
    with pytest.raises(ValueError):
        validate_readonly_sql("SELECT 1; DELETE FROM gold_city_summary")


def test_assistant_fallback_when_ollama_unavailable(monkeypatch):
    invalidate_assistant_cache()
    monkeypatch.setattr(assistant, "get_snowflake_data_version", lambda: "1:1")
    monkeypatch.setattr(assistant, "load_datasets_from_snowflake", lambda include_daily=False: _fake_db_datasets("1:1"))
    monkeypatch.setattr(ollama_nlu, "ollama_chat", lambda *a, **kw: (_ for _ in ()).throw(urllib.error.URLError("offline")))

    res = ask_dataset_assistant("Give me a summary")
    assert res["data_source"] == "snowflake"
    assert res["engine"] == "langgraph (fallback)"
    assert res["intent"] == "overview"
    assert "2 valid Silver rows" in res["answer"]


def test_assistant_without_data(monkeypatch):
    invalidate_assistant_cache()
    monkeypatch.setattr(assistant, "get_snowflake_data_version", lambda: "0:0")
    monkeypatch.setattr(
        assistant,
        "load_datasets_from_snowflake",
        lambda include_daily=False: {"data_version": "0:0", "metadata": {}, "silver": [], "silver_count": 0, "daily": [], "summary": [], "scd": [], "rejected": []},
    )
    res = ask_dataset_assistant("Which city is hottest?")
    assert res["intent"] == "no_data"
    assert "No cleaned dataset is available in Snowflake DB yet" in res["answer"]


def test_redis_cache_backend_and_invalidation(monkeypatch):
    class FakeRedis:
        def __init__(self):
            self.store = {}

        def ping(self):
            return True

        def get(self, key):
            return self.store.get(key)

        def setex(self, key, ttl, value):
            self.store[key] = value

        def scan_iter(self, match="*", count=200):
            prefix = match.rstrip("*")
            return [k for k in self.store if k.startswith(prefix)]

        def delete(self, *keys):
            for k in keys:
                self.store.pop(k, None)

    fake_redis = FakeRedis()
    monkeypatch.setattr(cache, "_get_redis", lambda: fake_redis)
    cache.invalidate_all_caches()

    backend = cache.set_cached_answer("Which city is hottest?", "1:1", {"answer": "Coimbatore"})
    assert backend == "redis"
    assert len(fake_redis.store) == 1

    hit, got_backend = cache.get_cached_answer("Which city is hottest?", "1:1")
    assert got_backend == "redis"
    assert hit["answer"] == "Coimbatore"

    cache.invalidate_all_caches()
    assert fake_redis.store == {}

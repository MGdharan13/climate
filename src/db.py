import json
import os
import re
import threading
from pathlib import Path
from src.analytics import get_sql_analytics
from src.cache import get_cached_gold, invalidate_all_caches, set_cached_gold

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:
    pass

SNOWFLAKE_ACCOUNT = os.getenv("SNOWFLAKE_ACCOUNT", "YWSCPYV-UQ85402")
SNOWFLAKE_USER = os.getenv("SNOWFLAKE_USER", "MGDHARAN7@GMAIL.COM")
SNOWFLAKE_PASSWORD = os.getenv("SNOWFLAKE_PASSWORD", "")
SNOWFLAKE_PASSCODE = os.getenv("SNOWFLAKE_PASSCODE", "")
SNOWFLAKE_AUTHENTICATOR = os.getenv("SNOWFLAKE_AUTHENTICATOR", "externalbrowser")
SNOWFLAKE_WAREHOUSE = os.getenv("SNOWFLAKE_WAREHOUSE", "COMPUTE_WH")
SNOWFLAKE_DATABASE = os.getenv("SNOWFLAKE_DATABASE", "CLIMATE")
SNOWFLAKE_SCHEMA = os.getenv("SNOWFLAKE_SCHEMA", "PUBLIC")
SNOWFLAKE_ROLE = os.getenv("SNOWFLAKE_ROLE", "ACCOUNTADMIN")


def get_connection():
    """Connect to Snowflake and ensure the climate database and schema exist."""
    if not (SNOWFLAKE_ACCOUNT and SNOWFLAKE_USER):
        raise ValueError("Set SNOWFLAKE_ACCOUNT and SNOWFLAKE_USER.")

    import snowflake.connector

    kwargs = {
        "account": SNOWFLAKE_ACCOUNT,
        "user": SNOWFLAKE_USER,
    }
    if SNOWFLAKE_PASSWORD:
        kwargs["password"] = SNOWFLAKE_PASSWORD
        if SNOWFLAKE_PASSCODE:
            kwargs["passcode"] = SNOWFLAKE_PASSCODE
    else:
        if SNOWFLAKE_AUTHENTICATOR == "externalbrowser" and (
            os.getenv("RENDER")
            or os.getenv("CI")
            or (os.name != "nt" and not os.getenv("DISPLAY") and not os.getenv("WAYLAND_DISPLAY"))
        ):
            raise ValueError("externalbrowser auth unavailable on headless server; set SNOWFLAKE_PASSWORD.")
        kwargs["authenticator"] = SNOWFLAKE_AUTHENTICATOR
    if SNOWFLAKE_WAREHOUSE:
        kwargs["warehouse"] = SNOWFLAKE_WAREHOUSE
    if SNOWFLAKE_ROLE:
        kwargs["role"] = SNOWFLAKE_ROLE
    kwargs["login_timeout"] = int(os.getenv("SNOWFLAKE_LOGIN_TIMEOUT", "15"))
    kwargs["network_timeout"] = int(os.getenv("SNOWFLAKE_NETWORK_TIMEOUT", "120"))

    conn = snowflake.connector.connect(**kwargs)
    with conn.cursor() as cur:
        try:
            cur.execute(f"USE DATABASE {SNOWFLAKE_DATABASE}")
        except Exception:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS {SNOWFLAKE_DATABASE}")
            cur.execute(f"USE DATABASE {SNOWFLAKE_DATABASE}")
        try:
            cur.execute(f"USE SCHEMA {SNOWFLAKE_SCHEMA}")
        except Exception:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {SNOWFLAKE_SCHEMA}")
            cur.execute(f"USE SCHEMA {SNOWFLAKE_SCHEMA}")
    return conn


def _create_tables(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS bronze_user_uploads (
            upload_id NUMBER AUTOINCREMENT,
            file_name VARCHAR(255),
            file_type VARCHAR(50),
            upload_status VARCHAR(20) DEFAULT 'PENDING',
            upload_time TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP(),
            record_count NUMBER DEFAULT 0,
            raw_data VARIANT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS silver_climate (
            city VARCHAR(100),
            observation_date DATE,
            temperature_c FLOAT,
            rainfall_mm FLOAT,
            humidity_pct FLOAT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_daily_climate (
            city VARCHAR(100),
            observation_date DATE,
            avg_temperature_c FLOAT,
            min_temperature_c FLOAT,
            max_temperature_c FLOAT,
            total_rainfall_mm FLOAT,
            avg_humidity_pct FLOAT,
            observation_count INT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_city_summary (
            city VARCHAR(100),
            mean_temperature_c FLOAT,
            total_rainfall_mm FLOAT,
            mean_humidity_pct FLOAT,
            days_observed INT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_dim_city_scd2 (
            city VARCHAR(100),
            climate_band VARCHAR(20),
            mean_temperature_c FLOAT,
            total_rainfall_mm FLOAT,
            effective_from VARCHAR(40),
            effective_to VARCHAR(40),
            is_current VARCHAR(10)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS quarantine_rejected (
            city VARCHAR(100),
            observation_date VARCHAR(50),
            temperature_c VARCHAR(50),
            rainfall_mm VARCHAR(50),
            humidity_pct VARCHAR(50),
            rejection_reason STRING
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS analytics_queries (
            query_id INT,
            title VARCHAR(200),
            sql_text STRING
        )
    """)


def _create_views(cur):
    cur.execute("""
        CREATE OR REPLACE VIEW V_CLIMATE_INSIGHTS AS
        SELECT
            s.city,
            s.mean_temperature_c,
            s.total_rainfall_mm,
            s.mean_humidity_pct,
            s.days_observed,
            d.climate_band
        FROM gold_city_summary s
        LEFT JOIN gold_dim_city_scd2 d
            ON s.city = d.city AND d.is_current = 'True'
    """)
    cur.execute("""
        CREATE OR REPLACE VIEW V_MOVING_7D_TEMP AS
        SELECT
            city,
            observation_date,
            avg_temperature_c,
            ROUND(AVG(avg_temperature_c) OVER (
                PARTITION BY city ORDER BY observation_date
                ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
            ), 2) AS moving_7d_avg_temp_c
        FROM gold_daily_climate
    """)
    cur.execute("""
        CREATE OR REPLACE VIEW V_CITY_RAINFALL_RANK AS
        SELECT
            city,
            mean_temperature_c,
            total_rainfall_mm,
            RANK() OVER (ORDER BY mean_temperature_c DESC) AS heat_rank,
            ROUND(RATIO_TO_REPORT(total_rainfall_mm) OVER () * 100, 2) AS rainfall_share_pct
        FROM gold_city_summary
    """)
    cur.execute("""
        CREATE OR REPLACE VIEW V_HOTTEST_DAY_PER_CITY AS
        SELECT
            city,
            observation_date,
            max_temperature_c,
            total_rainfall_mm
        FROM gold_daily_climate
        QUALIFY ROW_NUMBER() OVER (PARTITION BY city ORDER BY max_temperature_c DESC) = 1
    """)


def _replace_rows(cur, table: str, cols: list[str], rows: list[dict], batch_size: int = 16384):
    cur.execute(f"TRUNCATE TABLE IF EXISTS {table}")
    if not rows:
        return
    placeholders = ", ".join(["%s"] * len(cols))
    col_list = ", ".join(cols)
    sql = f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})"
    for start in range(0, len(rows), batch_size):
        chunk = [tuple(row.get(c) for c in cols) for row in rows[start:start + batch_size]]
        cur.executemany(sql, chunk)


def save_pipeline_to_snowflake(
    silver,
    daily,
    summary,
    scd_rows,
    rejected,
    raw_rows=None,
    run_id="",
    file_name="",
):
    """Save raw uploads, pipeline tables, SQL queries, and analytics views into Snowflake."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            _create_tables(cur)

            if raw_rows:
                file_type = Path(file_name).suffix.lstrip(".").upper() or "UNKNOWN"
                raw_json = json.dumps(raw_rows, default=str)
                if len(raw_json.encode("utf-8")) > 10 * 1024 * 1024:
                    raw_json = json.dumps(
                        {"truncated": True, "total_rows": len(raw_rows), "sample": raw_rows[:500]},
                        default=str,
                    )
                cur.execute(
                    "INSERT INTO bronze_user_uploads (file_name, file_type, upload_status, record_count, raw_data) "
                    "SELECT %s, %s, %s, %s, PARSE_JSON(%s)",
                    (file_name, file_type, "PROCESSED", len(raw_rows), raw_json),
                )

            _replace_rows(
                cur, "silver_climate",
                ["city", "observation_date", "temperature_c", "rainfall_mm", "humidity_pct"],
                silver,
            )
            _replace_rows(
                cur, "gold_daily_climate",
                ["city", "observation_date", "avg_temperature_c", "min_temperature_c",
                 "max_temperature_c", "total_rainfall_mm", "avg_humidity_pct", "observation_count"],
                daily,
            )
            _replace_rows(
                cur, "gold_city_summary",
                ["city", "mean_temperature_c", "total_rainfall_mm", "mean_humidity_pct", "days_observed"],
                summary,
            )
            _replace_rows(
                cur, "gold_dim_city_scd2",
                ["city", "climate_band", "mean_temperature_c", "total_rainfall_mm",
                 "effective_from", "effective_to", "is_current"],
                scd_rows,
            )
            _replace_rows(
                cur, "quarantine_rejected",
                ["city", "observation_date", "temperature_c", "rainfall_mm",
                 "humidity_pct", "rejection_reason"],
                rejected,
            )

            queries = [
                {"query_id": idx + 1, "title": q["title"], "sql_text": q["sql"]}
                for idx, q in enumerate(get_sql_analytics(silver, daily, summary, scd_rows, rejected))
            ]
            _replace_rows(cur, "analytics_queries", ["query_id", "title", "sql_text"], queries)
            _create_views(cur)
        conn.commit()
        invalidate_db_cache()
    finally:
        conn.close()


_CONN = None
_CONN_LOCK = threading.RLock()
_CACHE_LOCK = threading.Lock()
_GOLD_CACHE: dict = {"version": None, "datasets": None}

ALLOWED_READ_TABLES = {
    "gold_city_summary",
    "gold_daily_climate",
    "gold_dim_city_scd2",
    "silver_climate",
    "quarantine_rejected",
    "bronze_user_uploads",
    "analytics_queries",
    "v_climate_insights",
    "v_city_rainfall_rank",
    "v_hottest_day_per_city",
}
_FORBIDDEN_SQL_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|create|merge|grant|revoke|call|exec|put|get|copy)\b",
    re.IGNORECASE,
)


def get_pooled_connection():
    """Return a reusable thread-safe Snowflake connection, reconnecting if closed."""
    global _CONN
    with _CONN_LOCK:
        if _CONN is not None:
            try:
                if not _CONN.is_closed():
                    return _CONN
            except Exception:
                pass
        _CONN = get_connection()
        return _CONN


def invalidate_db_cache() -> None:
    """Invalidate cached Gold-layer datasets in memory and Redis when underlying data changes."""
    with _CACHE_LOCK:
        _GOLD_CACHE["version"] = None
        _GOLD_CACHE["datasets"] = None
    invalidate_all_caches()


def get_snowflake_data_version(cur=None) -> str:
    """Return a lightweight version key reflecting the latest Snowflake upload."""
    own_cur = cur is None
    if own_cur:
        conn = get_pooled_connection()
        cur = conn.cursor()
    try:
        cur.execute("SELECT COALESCE(MAX(upload_id), 0), COUNT(*) FROM bronze_user_uploads")
        row = cur.fetchone() or (0, 0)
        return f"{int(row[0] or 0)}:{int(row[1] or 0)}"
    finally:
        if own_cur:
            cur.close()


def validate_readonly_sql(sql: str) -> str:
    """Ensure LLM-generated SQL is a single safe SELECT/WITH query on Lakehouse tables."""
    cleaned = (sql or "").strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("Empty SQL query")
    if ";" in cleaned:
        raise ValueError("Multiple SQL statements are not allowed")
    upper = cleaned.lstrip("(").upper()
    if not (upper.startswith("SELECT") or upper.startswith("WITH")):
        raise ValueError("Only SELECT queries are allowed")
    if _FORBIDDEN_SQL_RE.search(cleaned):
        raise ValueError("Mutating SQL keywords are not allowed")
    if "LIMIT" not in upper:
        cleaned = f"{cleaned} LIMIT 25"
    return cleaned


def execute_readonly_sql(sql: str) -> list[dict]:
    """Validate and execute a read-only SQL query against Snowflake using the pooled connection."""
    safe_sql = validate_readonly_sql(sql)
    with _CONN_LOCK:
        conn = get_pooled_connection()
        try:
            with conn.cursor() as cur:
                return _fetch_dicts(cur, safe_sql)
        except Exception:
            global _CONN
            _CONN = None
            conn = get_pooled_connection()
            with conn.cursor() as cur:
                return _fetch_dicts(cur, safe_sql)


def _fetch_dicts(cur, sql: str) -> list[dict]:
    cur.execute(sql)
    cols = [d[0].lower() for d in (cur.description or [])]
    rows = []
    for rec in cur.fetchall():
        row = {}
        for col, val in zip(cols, rec):
            if hasattr(val, "isoformat"):
                row[col] = val.isoformat()
            else:
                row[col] = val
        rows.append(row)
    return rows


def load_datasets_from_snowflake(include_daily: bool = False) -> dict:
    """Load Gold, Quarantine, and Silver/Bronze metadata from Snowflake with versioned caching."""
    with _CONN_LOCK:
        conn = get_pooled_connection()
        with conn.cursor() as cur:
            version = get_snowflake_data_version(cur)
            with _CACHE_LOCK:
                cached = _GOLD_CACHE.get("datasets")
                if _GOLD_CACHE.get("version") == version and cached is not None:
                    if not include_daily or cached.get("daily"):
                        return {**cached, "data_version": version}

            redis_cached = get_cached_gold(version)
            if redis_cached is not None and (not include_daily or redis_cached.get("daily")):
                with _CACHE_LOCK:
                    _GOLD_CACHE["version"] = version
                    _GOLD_CACHE["datasets"] = redis_cached
                return {**redis_cached, "data_version": version}

            summary = _fetch_dicts(
                cur,
                "SELECT city, mean_temperature_c, total_rainfall_mm, mean_humidity_pct, days_observed "
                "FROM gold_city_summary",
            )
            daily = (
                _fetch_dicts(
                    cur,
                    "SELECT city, observation_date, avg_temperature_c, min_temperature_c, "
                    "max_temperature_c, total_rainfall_mm, avg_humidity_pct, observation_count "
                    "FROM gold_daily_climate",
                )
                if include_daily
                else []
            )
            scd = _fetch_dicts(
                cur,
                "SELECT city, climate_band, mean_temperature_c, total_rainfall_mm, "
                "effective_from, effective_to, is_current "
                "FROM gold_dim_city_scd2",
            )
            rejected = _fetch_dicts(
                cur,
                "SELECT city, observation_date, temperature_c, rainfall_mm, humidity_pct, rejection_reason "
                "FROM quarantine_rejected",
            )
            cur.execute("SELECT COUNT(*) FROM silver_climate")
            silver_count = int((cur.fetchone() or [0])[0] or 0)

            cur.execute(
                "SELECT file_name, record_count FROM bronze_user_uploads "
                "ORDER BY upload_id DESC LIMIT 1"
            )
            latest = cur.fetchone()
            metadata = {
                "input_file": latest[0] if latest else "snowflake",
                "bronze_rows": int(latest[1] or 0) if latest else silver_count + len(rejected),
                "silver_rows": silver_count,
                "rejected_rows": len(rejected),
            }

            datasets = {
                "data_version": version,
                "metadata": metadata,
                "silver": [],
                "silver_count": silver_count,
                "daily": daily,
                "summary": summary,
                "scd": scd,
                "rejected": rejected,
            }
            with _CACHE_LOCK:
                _GOLD_CACHE["version"] = version
                _GOLD_CACHE["datasets"] = datasets
            if not include_daily:
                set_cached_gold(version, datasets)
            return datasets

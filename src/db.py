import os
import pymysql

MYSQL_HOST = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "root")
MYSQL_DB = os.getenv("MYSQL_DB", "climate")


def get_connection():
    """Connect to MySQL and ensure the climate database exists."""
    conn = pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        autocommit=True,
    )
    with conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{MYSQL_DB}`")
    conn.select_db(MYSQL_DB)
    return conn


def _create_tables(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS silver_climate (
            city VARCHAR(100),
            observation_date DATE,
            temperature_c DOUBLE,
            rainfall_mm DOUBLE,
            humidity_pct DOUBLE NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_daily_climate (
            city VARCHAR(100),
            observation_date DATE,
            avg_temperature_c DOUBLE,
            min_temperature_c DOUBLE,
            max_temperature_c DOUBLE,
            total_rainfall_mm DOUBLE,
            avg_humidity_pct DOUBLE NULL,
            observation_count INT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_city_summary (
            city VARCHAR(100),
            mean_temperature_c DOUBLE,
            total_rainfall_mm DOUBLE,
            mean_humidity_pct DOUBLE NULL,
            days_observed INT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS gold_dim_city_scd2 (
            city VARCHAR(100),
            climate_band VARCHAR(20),
            mean_temperature_c DOUBLE,
            total_rainfall_mm DOUBLE,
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
            rejection_reason TEXT
        )
    """)


def _replace_rows(cur, table: str, cols: list[str], rows: list[dict]):
    cur.execute(f"TRUNCATE TABLE `{table}`")
    if not rows:
        return
    placeholders = ", ".join(["%s"] * len(cols))
    col_list = ", ".join(f"`{c}`" for c in cols)
    values = [tuple(row.get(c) for c in cols) for row in rows]
    cur.executemany(f"INSERT INTO `{table}` ({col_list}) VALUES ({placeholders})", values)


def save_pipeline_to_mysql(silver, daily, summary, scd_rows, rejected):
    """Save all pipeline outputs into the MySQL climate database."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            _create_tables(cur)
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
    finally:
        conn.close()


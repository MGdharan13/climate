from collections import defaultdict


def _num(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def get_sql_analytics(silver: list[dict], daily: list[dict], summary: list[dict], scd: list[dict], rejected: list[dict]) -> list[dict]:
    """Return the 6 SQL analysis queries along with their computed results."""
    hottest_cities = sorted(
        summary,
        key=lambda r: _num(r.get("mean_temperature_c")),
        reverse=True,
    )

    rainiest_days = sorted(
        [
            {
                "city": r.get("city"),
                "observation_date": r.get("observation_date"),
                "total_rainfall_mm": r.get("total_rainfall_mm"),
                "avg_temperature_c": r.get("avg_temperature_c"),
            }
            for r in daily
        ],
        key=lambda r: _num(r.get("total_rainfall_mm")),
        reverse=True,
    )[:10]

    monthly_groups = defaultdict(list)
    for r in daily:
        month = str(r.get("observation_date", ""))[:7]
        if month:
            monthly_groups[(r.get("city", ""), month)].append(r)

    monthly_trend = []
    for (city, month), rows in sorted(monthly_groups.items()):
        avg_temp = round(sum(_num(x.get("avg_temperature_c")) for x in rows) / len(rows), 2)
        total_rain = round(sum(_num(x.get("total_rainfall_mm")) for x in rows), 2)
        monthly_trend.append({
            "city": city,
            "month": month,
            "monthly_avg_temp_c": avg_temp,
            "monthly_rainfall_mm": total_rain,
        })

    hot_humid = sorted(
        [
            r for r in silver
            if _num(r.get("temperature_c"), -999) > 35 and _num(r.get("humidity_pct"), -1) >= 70
        ],
        key=lambda r: _num(r.get("temperature_c")),
        reverse=True,
    )[:20]

    scd_history = sorted(
        scd,
        key=lambda r: (str(r.get("city", "")), str(r.get("effective_from", ""))),
        reverse=False,
    )

    reason_counts = defaultdict(int)
    for r in rejected:
        reason_counts[r.get("rejection_reason", "unknown")] += 1
    rejection_summary = sorted(
        [{"rejection_reason": k, "rejected_count": v} for k, v in reason_counts.items()],
        key=lambda r: r["rejected_count"],
        reverse=True,
    )

    return [
        {
            "title": "1. Hottest Cities Overall (City Summary)",
            "sql": (
                "SELECT city, mean_temperature_c, total_rainfall_mm, mean_humidity_pct, days_observed\n"
                "FROM gold_city_summary\n"
                "ORDER BY mean_temperature_c DESC;"
            ),
            "chart_type": "bar",
            "label_key": "city",
            "value_key": "mean_temperature_c",
            "unit": "°C",
            "rows": hottest_cities,
        },
        {
            "title": "2. Top 10 Rainiest City-Days",
            "sql": (
                "SELECT city, observation_date, total_rainfall_mm, avg_temperature_c\n"
                "FROM gold_daily_climate\n"
                "ORDER BY total_rainfall_mm DESC\n"
                "LIMIT 10;"
            ),
            "chart_type": "column",
            "label_key": "city",
            "value_key": "total_rainfall_mm",
            "unit": "mm",
            "rows": rainiest_days,
        },
        {
            "title": "3. Monthly Average Temperature & Rainfall by City",
            "sql": (
                "SELECT city, TO_CHAR(observation_date, 'YYYY-MM') AS month,\n"
                "       ROUND(AVG(avg_temperature_c), 2) AS monthly_avg_temp_c,\n"
                "       ROUND(SUM(total_rainfall_mm), 2) AS monthly_rainfall_mm\n"
                "FROM gold_daily_climate\n"
                "GROUP BY city, TO_CHAR(observation_date, 'YYYY-MM')\n"
                "ORDER BY city, month;"
            ),
            "chart_type": "line",
            "label_key": "month",
            "value_key": "monthly_avg_temp_c",
            "unit": "°C",
            "rows": monthly_trend,
        },
        {
            "title": "4. Hot & Humid Days (Temp > 35°C & Humidity >= 70%)",
            "sql": (
                "SELECT city, observation_date, temperature_c, humidity_pct, rainfall_mm\n"
                "FROM silver_climate\n"
                "WHERE temperature_c > 35 AND humidity_pct >= 70\n"
                "ORDER BY temperature_c DESC;"
            ),
            "chart_type": "bar",
            "label_key": "city",
            "value_key": "temperature_c",
            "unit": "°C",
            "rows": hot_humid,
        },
        {
            "title": "5. City Climate Bands & History (SCD Type 2)",
            "sql": (
                "SELECT city, climate_band, mean_temperature_c, total_rainfall_mm,\n"
                "       effective_from, effective_to, is_current\n"
                "FROM gold_dim_city_scd2\n"
                "ORDER BY city, effective_from DESC;"
            ),
            "chart_type": "pie",
            "label_key": "climate_band",
            "value_key": "mean_temperature_c",
            "unit": "rows",
            "rows": scd_history,
        },
        {
            "title": "6. Data Quality Summary by Rejection Reason",
            "sql": (
                "SELECT rejection_reason, COUNT(*) AS rejected_count\n"
                "FROM quarantine_rejected\n"
                "GROUP BY rejection_reason\n"
                "ORDER BY rejected_count DESC;"
            ),
            "chart_type": "column",
            "label_key": "rejection_reason",
            "value_key": "rejected_count",
            "unit": "rows",
            "rows": rejection_summary,
        },
    ]


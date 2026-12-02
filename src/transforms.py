from src.validation import normalize_columns


def clean_climate(records):
    """Clean data and remove duplicates."""

    cleaned = []
    seen = set()

    for row in records:
        # Normalize column names
        columns = normalize_columns(row.keys())
        row = dict(zip(columns, row.values()))

        city = row["city"].strip()
        obs_date = row["observation_date"]

        # Convert values to numbers
        temperature = float(row["temperature_c"])
        rainfall = float(row.get("rainfall_mm") or 0)

        humidity = row.get("humidity_pct")
        humidity = float(humidity) if humidity else None

        # Remove duplicate city and date combinations
        key = (city, obs_date)

        if key in seen:
            continue

        seen.add(key)

        cleaned.append({
            "city": city,
            "observation_date": obs_date,
            "temperature_c": temperature,
            "rainfall_mm": rainfall,
            "humidity_pct": humidity
        })

    return cleaned


def build_gold(silver):
    """Create daily climate data and city summaries."""

    daily = []

    # Group records by city and date
    groups = {}

    for row in silver:
        key = (row["city"], row["observation_date"])

        if key not in groups:
            groups[key] = []

        groups[key].append(row)

    # Calculate daily metrics
    for (city, obs_date), rows in groups.items():

        temperatures = [r["temperature_c"] for r in rows]
        rainfall = [r["rainfall_mm"] for r in rows]

        humidity = [
            r["humidity_pct"]
            for r in rows
            if r["humidity_pct"] is not None
        ]

        daily.append({
            "city": city,
            "observation_date": obs_date,
            "avg_temperature_c": round(
                sum(temperatures) / len(temperatures), 2
            ),
            "min_temperature_c": min(temperatures),
            "max_temperature_c": max(temperatures),
            "total_rainfall_mm": round(sum(rainfall), 2),
            "avg_humidity_pct": (
                round(sum(humidity) / len(humidity), 2)
                if humidity else None
            ),
            "observation_count": len(rows)
        })

    # Group daily records by city
    city_groups = {}

    for row in daily:
        city = row["city"]

        if city not in city_groups:
            city_groups[city] = []

        city_groups[city].append(row)

    # Calculate city summaries
    city_summary = []

    for city, rows in city_groups.items():

        temperatures = [r["avg_temperature_c"] for r in rows]
        rainfall = [r["total_rainfall_mm"] for r in rows]

        humidity = [
            r["avg_humidity_pct"]
            for r in rows
            if r["avg_humidity_pct"] is not None
        ]

        city_summary.append({
            "city": city,
            "mean_temperature_c": round(
                sum(temperatures) / len(temperatures), 2
            ),
            "total_rainfall_mm": round(sum(rainfall), 2),
            "mean_humidity_pct": (
                round(sum(humidity) / len(humidity), 2)
                if humidity else None
            ),
            "days_observed": len(rows)
        })

    return daily, city_summary
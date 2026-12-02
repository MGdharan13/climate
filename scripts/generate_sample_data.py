import csv
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "sample" / "climate_sample.csv"


def generate() -> Path:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    random.seed(17)
    cities = ["Chennai", "Coimbatore", "Bengaluru", "Hyderabad", "Kochi"]
    start = date(2026, 1, 1)

    rows = []
    for day in range(30):
        obs_date = (start + timedelta(days=day)).isoformat()
        for city in cities:
            rows.append({
                "city": city,
                "observation_date": obs_date,
                "temperature_c": round(random.uniform(22, 39), 1),
                "rainfall_mm": round(random.uniform(0, 18), 1),
                "humidity_pct": round(random.uniform(35, 92), 1),
            })

    # Add one invalid row to demonstrate quarantine
    rows.append({
        "city": "",
        "observation_date": "not-a-date",
        "temperature_c": 120,
        "rainfall_mm": -1,
        "humidity_pct": 140,
    })

    with OUT.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    return OUT


if __name__ == "__main__":
    print(generate())

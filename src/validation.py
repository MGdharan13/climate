import math

REQUIRED_COLUMNS = {"city", "observation_date", "temperature_c"}


def normalize_columns(columns):
    return [str(col).strip().lower().replace(" ", "_") for col in columns]


def _is_blank(value):
    return value is None or str(value).strip() == "" or str(value).strip().lower() == "nan"


def _parse_number(value):
    num = float(value)
    if math.isnan(num) or math.isinf(num):
        raise ValueError("NaN or Inf")
    return num


def validate_record(record):
    """Return a list of validation error codes for one normalized record."""
    errors = []

    if _is_blank(record.get("city")):
        errors.append("missing_city")

    if _is_blank(record.get("observation_date")):
        errors.append("missing_observation_date")

    try:
        temp = _parse_number(record.get("temperature_c"))
        if not -90 <= temp <= 65:
            errors.append("temperature_out_of_range")
    except (TypeError, ValueError):
        errors.append("invalid_temperature")

    rainfall = record.get("rainfall_mm", 0)
    if not _is_blank(rainfall):
        try:
            if _parse_number(rainfall) < 0:
                errors.append("negative_rainfall")
        except (TypeError, ValueError):
            errors.append("invalid_rainfall")

    humidity = record.get("humidity_pct")
    if not _is_blank(humidity):
        try:
            if not 0 <= _parse_number(humidity) <= 100:
                errors.append("humidity_out_of_range")
        except (TypeError, ValueError):
            errors.append("invalid_humidity")

    return errors

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT_DIR / "data"))

LAYERS = ["bronze", "silver", "gold", "quarantine", "metadata"]
for layer in LAYERS:
    (DATA_DIR / layer).mkdir(parents=True, exist_ok=True)

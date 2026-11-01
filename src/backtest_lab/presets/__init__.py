"""Starter strategies shipped with the app; each folder holds ``spec.json`` and ``tutorial.md``."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PRESET_DIR = Path(__file__).parent
ORDER = ["buy_and_hold", "sma_crossover", "rsi_mean_reversion", "bollinger_breakout", "macd_trend", "donchian_breakout"]
DIFFICULTY = {
    "buy_and_hold": "beginner",
    "sma_crossover": "beginner",
    "rsi_mean_reversion": "intermediate",
    "bollinger_breakout": "intermediate",
    "macd_trend": "intermediate",
    "donchian_breakout": "intermediate",
}


@lru_cache(maxsize=None)
def load_preset(preset_id: str) -> dict:
    """Return a preset's id, spec and tutorial markdown; raises KeyError if unknown."""
    if preset_id not in ORDER:
        raise KeyError(preset_id)
    folder = PRESET_DIR / preset_id
    spec = json.loads((folder / "spec.json").read_text())
    return {
        "id": preset_id,
        "name": spec["metadata"]["name"],
        "description": spec["metadata"].get("description", ""),
        "tags": spec["metadata"].get("tags", []),
        "difficulty": DIFFICULTY[preset_id],
        "spec": spec,
        "tutorial": (folder / "tutorial.md").read_text(),
    }


def list_presets() -> list[dict]:
    """Return all presets in gallery order."""
    return [load_preset(p) for p in ORDER]

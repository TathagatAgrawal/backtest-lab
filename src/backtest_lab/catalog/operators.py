"""Catalog of condition operators exposed to the GUI and API."""

OPERATORS: list[dict] = [
    {"op": "gt", "label": "is above", "kind": "compare", "description": "left > right on the current bar."},
    {"op": "gte", "label": "is at or above", "kind": "compare", "description": "left >= right on the current bar."},
    {"op": "lt", "label": "is below", "kind": "compare", "description": "left < right on the current bar."},
    {"op": "lte", "label": "is at or below", "kind": "compare", "description": "left <= right on the current bar."},
    {
        "op": "crosses_above",
        "label": "crosses above",
        "kind": "compare",
        "description": "left > right now, and left <= right on the previous bar.",
    },
    {
        "op": "crosses_below",
        "label": "crosses below",
        "kind": "compare",
        "description": "left < right now, and left >= right on the previous bar.",
    },
    {"op": "rising", "label": "is rising over", "kind": "trend", "description": "value > value N bars ago."},
    {"op": "falling", "label": "is falling over", "kind": "trend", "description": "value < value N bars ago."},
    {"op": "always", "label": "always", "kind": "constant", "description": "Always true (e.g. buy and hold)."},
]

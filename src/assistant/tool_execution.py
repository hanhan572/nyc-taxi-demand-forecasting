"""Expose the read-only query allowlist to the CLI and Responses API."""

import json

from . import queries
from .backend import DemandBackend, MAX_LOCATION_ID

_LOCATION = {
    "type": "integer", "minimum": 1, "maximum": MAX_LOCATION_ID,
    "description": "NYC TLC pickup location ID",
}
_HOUR = {
    "type": "string",
    "description": "ISO-8601 datetime with offset or Z, aligned to a whole New York City hour",
}
_START = {**_HOUR, "description": "Inclusive start as a whole NYC local hour with an ISO-8601 offset"}
_END = {**_HOUR, "description": "Exclusive end as a whole NYC local hour with an ISO-8601 offset"}

_TOOLS = {
    "get_hourly_demand": (
        queries.get_hourly_demand,
        "Look up observed historical pickups for one zone and hour.",
        {"location_id": _LOCATION, "hour": _HOUR},
    ),
    "get_high_demand_zones": (
        queries.get_high_demand_zones,
        "Rank zones by observed historical pickups over a time window. Use a limit of 3 if unspecified.",
        {"start_hour": _START, "end_hour": _END, "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
    ),
    "compare_zones": (
        queries.compare_zones,
        "Compare observed historical pickup totals for two to five distinct zones over a time window.",
        {
            "location_ids": {"type": "array", "items": _LOCATION, "minItems": 2, "maxItems": 5},
            "start_hour": _START,
            "end_hour": _END,
        },
    ),
    "get_forecast": (
        queries.get_forecast,
        "Look up an exported model prediction for one zone and hour. A prediction may be unavailable.",
        {"location_id": _LOCATION, "forecast_hour": _HOUR},
    ),
}
TOOL_DEFINITIONS = [
    {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object", "properties": fields,
            "required": list(fields), "additionalProperties": False,
        },
    }
    for name, (_, description, fields) in _TOOLS.items()
]


def dispatch_tool(name: str, arguments: dict, *, backend: DemandBackend | None = None) -> dict:
    """Check the allowlist and argument keys before the query validates values."""
    if not isinstance(name, str) or name not in _TOOLS:
        return {"status": "error", "message": "Unknown tool."}
    if not isinstance(arguments, dict):
        return {"status": "error", "message": "Tool arguments must be an object."}
    function, _, fields = _TOOLS[name]
    if arguments.keys() != fields.keys():
        return {"status": "error", "message": "Tool arguments must match the required fields."}
    try:
        return function(**arguments, backend=backend)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def dispatch_json(name: str, arguments: str, *, backend: DemandBackend | None = None) -> dict:
    """Decode bounded JSON from a tool call without treating text as code."""
    if not isinstance(arguments, str) or len(arguments) > 2048:
        return {"status": "error", "message": "Invalid tool arguments."}
    try:
        decoded = json.loads(arguments, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        return {"status": "error", "message": "Invalid JSON arguments."}
    return dispatch_tool(name, decoded, backend=backend)

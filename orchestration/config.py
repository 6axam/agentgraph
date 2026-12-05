"""Validated, portable agent configurations; only the mock runtime is enabled."""

from copy import deepcopy
import math


DEFAULT_CONFIG = {
    "runtime": "mock", "model": "mock-engineer", "reasoning_effort": "low",
    "master_prompt": "Work within your assigned task and report your result.",
    "skills": [], "agents_md": "", "mcp_servers": [],
    "permissions": {"network": False, "shell": False, "write": False},
    "resources": {"max_parallel": 1, "timeout_seconds": 30, "memory_mb": 256},
    "budget": {"max_tokens": 10000, "max_cost_usd": 1.0},
}


def number(value, label, low, high, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f"{label} must be a finite number")
    if integer and not isinstance(value, int):
        raise ValueError(f"{label} must be an integer")
    if not low <= value <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return value


def text(value, label, limit=1000, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError(f"{label} must be a string of 1–{limit} characters")
    return value


def object_only(value, allowed, label):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError(f"Invalid {label}; allowed fields: {', '.join(allowed)}")


def configuration(value=None, previous=None):
    value = {} if value is None else value
    object_only(value, DEFAULT_CONFIG, "agent configuration")
    result = deepcopy(previous or DEFAULT_CONFIG)
    for key, item in value.items():
        if key in ("permissions", "resources", "budget"):
            object_only(item, DEFAULT_CONFIG[key], key)
            result[key].update(item)
        else:
            result[key] = deepcopy(item)
    if result["runtime"] != "mock":
        raise ValueError("Only the offline mock runtime is enabled")
    text(result["model"], "model", 120)
    if result["reasoning_effort"] not in ("none", "low", "medium", "high"):
        raise ValueError("Unknown reasoning effort")
    text(result["master_prompt"], "master_prompt", 32000, empty=True)
    text(result["agents_md"], "AGENTS.md content", 32000, empty=True)
    for field in ("skills", "mcp_servers"):
        if not isinstance(result[field], list) or len(result[field]) > 32:
            raise ValueError(f"{field} must be a list with at most 32 entries")
        for item in result[field]:
            text(item, field, 120)
    for key, enabled in result["permissions"].items():
        if type(enabled) is not bool:
            raise ValueError(f"Permission {key} must be boolean")
        if enabled:
            raise ValueError("Mock mode cannot grant network, shell or filesystem execution permissions")
    r = result["resources"]
    number(r["max_parallel"], "agent parallelism", 1, 8, True)
    number(r["timeout_seconds"], "timeout", .1, 600)
    number(r["memory_mb"], "memory declaration", 16, 16384, True)
    number(result["budget"]["max_tokens"], "token budget", 1, 10000000, True)
    number(result["budget"]["max_cost_usd"], "cost budget", 0, 10000)
    return result


def mock_options(value=None, depth=0):
    value = {} if value is None else value
    object_only(value, ("duration_ms", "fail", "delegate", "output"), "mock options")
    if depth > 8:
        raise ValueError("Mock delegation specification is too deep")
    result = {"duration_ms": 500, "fail": False, "delegate": [], **deepcopy(value)}
    number(result["duration_ms"], "mock duration", 10, 600000, True)
    if type(result["fail"]) is not bool:
        raise ValueError("Mock fail must be boolean")
    if "output" in result:
        text(result["output"], "mock output", 10000, empty=True)
    if not isinstance(result["delegate"], list) or len(result["delegate"]) > 8:
        raise ValueError("Mock delegation accepts at most 8 children")
    for child in result["delegate"]:
        object_only(child, ("title", "agent_id", "mock"), "delegated task")
        text(child.get("title"), "delegated title", 500)
        child["mock"] = mock_options(child.get("mock"), depth + 1)
    return result

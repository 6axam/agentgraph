"""Offline, read-only model suitability estimates; never dispatches requests."""

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Policy:
    input_fraction: float = 0.60
    output_fraction: float = 0.60
    min_samples: int = 3
    free_only: bool = True
    max_seconds: float = 900
    tool_latency_seconds: float = 30


def rough_tokens(text: str) -> int:
    """Conservative byte-based estimate; it is not a model tokenizer."""
    return math.ceil(len(text.encode("utf-8")) / 3 * 1.25)


def estimate_work(components):
    keys = ("instruction", "selected_context", "tool_overhead", "safety_margin",
            "implementation", "tests", "explanation", "retry_margin")
    if any(not isinstance(components.get(key), int) or components[key] < 0 for key in keys):
        raise ValueError("All task estimates must be non-negative integer tokens")
    return {"input_est": sum(components[key] for key in keys[:4]),
            "output_est": sum(components[key] for key in keys[4:])}


def _percentile(values, fraction):
    values = sorted(values)
    return values[max(0, math.ceil(fraction * len(values)) - 1)]


def assess(model, work, required_capabilities=(), policy=Policy()):
    reasons = []
    context, output = model.get("max_context"), model.get("max_output")
    if model.get("availability") != "available":
        reasons.append("availability is not confirmed")
    if policy.free_only and model.get("zero_cost_verified") is not True:
        reasons.append("zero cost is not verified")
    if not isinstance(context, int) or context <= 0:
        reasons.append("context limit is unknown")
    elif work["input_est"] > context * policy.input_fraction:
        reasons.append("input exceeds safe context budget")
    if not isinstance(output, int) or output <= 0:
        reasons.append("output limit is unknown")
    elif work["output_est"] > output * policy.output_fraction:
        reasons.append("output exceeds safe output budget")
    capabilities = model.get("capabilities")
    if not isinstance(capabilities, dict):
        capabilities = {}
    for capability in required_capabilities:
        if capabilities.get(capability) is not True:
            reasons.append(f"capability not verified: {capability}")
    observations = []
    samples = model.get("observations")
    if not isinstance(samples, list):
        samples = []
    for item in samples:
        if not isinstance(item, dict):
            continue
        ttft, tokens, elapsed = item.get("ttft_seconds"), item.get("output_tokens"), item.get("generation_seconds")
        if (item.get("valid") is True and item.get("completed") is True and
                isinstance(ttft, (int, float)) and math.isfinite(ttft) and ttft >= 0 and
                isinstance(tokens, (int, float)) and math.isfinite(tokens) and tokens > 0 and
                isinstance(elapsed, (int, float)) and math.isfinite(elapsed) and elapsed > 0):
            observations.append((ttft, tokens / elapsed))
    prediction = None
    if len(observations) >= policy.min_samples:
        prediction = _percentile([x[0] for x in observations], .95) + work["output_est"] / max(_percentile([x[1] for x in observations], .25), .001) + policy.tool_latency_seconds
        if prediction > policy.max_seconds:
            reasons.append("predicted time exceeds policy")
    status = "rejected" if reasons else "eligible" if prediction is not None else "unmeasured"
    return {"id": model.get("id", "unknown"), "status": status, "reasons": reasons,
            "input_est": work["input_est"], "output_est": work["output_est"],
            "predicted_seconds": round(prediction, 1) if prediction is not None else None,
            "valid_samples": len(observations), "dispatch": "disabled"}


def advise(models, work, required_capabilities=(), policy=Policy()):
    results = [assess(model, work, required_capabilities, policy) for model in models]
    eligible = [result for result in results if result["status"] == "eligible"]
    eligible.sort(key=lambda result: (result["predicted_seconds"], result["id"]))
    return {"recommendation": eligible[0]["id"] if eligible else None,
            "status": "recommended" if eligible else "blocked_or_unmeasured",
            "results": results, "dispatch": "disabled"}

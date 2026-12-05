"""Executor boundary. No SDK import, subprocess, HTTP client or model request."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
import hashlib
import time


@dataclass(frozen=True)
class RuntimeContext:
    task: dict
    config: dict
    workspace: str | None = None


class RuntimeFailure(Exception):
    def __init__(self, message, status="failed", usage=None):
        super().__init__(message)
        self.status = status
        self.usage = usage or {}


class AgentRuntime(ABC):
    """Future SDK adapters must preserve cancellation, usage and isolation.

    The scheduler owns identity, dependencies, delegation and persistence.
    An adapter receives an isolated execution snapshot, cooperative cancellation
    and a log callback. It returns only serializable results and child requests.
    """
    name = "abstract"
    simulation = False

    @abstractmethod
    def estimate(self, context):
        """Return a conservative usage reservation before admission."""

    @abstractmethod
    def run(self, context, cancelled, log):
        """Return {result, usage, delegates}; never mutate scheduler state."""


class MockAdapter(AgentRuntime):
    name = "mock"
    simulation = True

    def estimate(self, context):
        digest = hashlib.sha256(context.task["title"].encode()).digest()
        tokens_in = 128 + len(context.task["title"]) + len(context.config["master_prompt"]) // 4
        tokens_out = 64 + digest[0]
        cached = int(tokens_in * (digest[1] % 70) / 100)
        # Deliberately invented simulation tariffs, never provider prices.
        cost = ((tokens_in - cached) * .1 + cached * .02 + tokens_out * .2) / 1000000
        return {"input_tokens": tokens_in, "output_tokens": tokens_out,
                "cached_tokens": cached, "cost_usd": round(cost, 9), "simulation": True}

    def run(self, context, cancelled, log):
        options = context.task["mock"]
        duration = options["duration_ms"] / 1000
        timeout = context.config["resources"]["timeout_seconds"]
        usage = self.estimate(context)
        started = time.monotonic()
        log("SIMULATION: mock execution started; no shell or model is invoked")
        for step in range(1, 6):
            remaining = min(duration * step / 5, timeout) - (time.monotonic() - started)
            if cancelled.wait(max(0, remaining)):
                raise RuntimeFailure("SIMULATION: execution interrupted", "cancelled", usage)
            if time.monotonic() - started >= timeout:
                raise RuntimeFailure("SIMULATION: resource timeout exceeded", "failed", usage)
            log(f"SIMULATION: step {step}/5")
        if options["fail"]:
            raise RuntimeFailure("SIMULATION: requested mock failure", usage=usage)
        return {"result": options.get("output", f"SIMULATION: completed {context.task['title']}"),
                "usage": usage, "delegates": options["delegate"]}

"""Local stdio MCP tools for an external coordinator; mock runtime only.

Implements the 2025-11-25/2025-06-18 initialization-era MCP tools subset.
No model provider, paid API, subprocess shell, or sampling capability.
Optional HTTP proxy mode connects only to the existing loopback UI backend.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys


VERSIONS = ("2025-11-25", "2025-06-18")
MAX_MESSAGE = 1024 * 1024


def _schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


STRING = {"type": "string"}
OBJECT = {"type": "object"}


def tool_definitions():
    definitions = [
        ("state", "Read platform state, DAGs and SIMULATION usage.", _schema(), True),
        ("events", "Read persisted platform events after a sequence cursor.", _schema({"after": {"type": "integer", "minimum": 0}}), True),
        ("create_agent", "Register an agent with mock-only configuration.", _schema({"name": STRING, "config": OBJECT, "parent_id": STRING}, ("name",)), False),
        ("update_agent", "Edit a registered mock agent configuration.", _schema({"agent_id": STRING, "data": OBJECT}, ("agent_id", "data")), False),
        ("create_session", "Create a SIMULATION session with depth, concurrency and budget limits.", _schema({"name": STRING, "max_depth": {"type": "integer"}, "max_parallel": {"type": "integer"}, "budget_usd": {"type": "number"}}, ("name",)), False),
        ("create_task", "Create a mock task with explicit dependencies; never calls an LLM.", _schema({"session_id": STRING, "agent_id": STRING, "title": STRING, "depends_on": {"type": "array", "items": STRING}, "parent_id": STRING, "mock": OBJECT}, ("session_id", "agent_id", "title")), False),
        ("update_task", "Edit a pending task's title, mock options or acyclic dependencies.", _schema({"task_id": STRING, "data": OBJECT}, ("task_id", "data")), False),
        ("delegate", "Delegate a mock child task subject to session depth and budget limits.", _schema({"task_id": STRING, "data": OBJECT}, ("task_id", "data")), False),
        ("control", "Start, stop, cancel or retry a session, task or agent in SIMULATION.", _schema({"kind": {"type": "string", "enum": ["agents", "sessions", "tasks"]}, "id": STRING, "action": {"type": "string", "enum": ["start", "stop", "cancel", "retry"]}}, ("kind", "id", "action")), False),
        ("upsert_catalog", "Save model/skill/MCP/permission metadata; does not execute skills or connect MCP servers.", _schema({"kind": {"type": "string", "enum": ["models", "skills", "mcp_servers", "permission_profiles"]}, "item": OBJECT}, ("kind", "item")), False),
        ("git_list", "Inspect real managed Git worktrees (not simulated).", _schema(), True),
        ("git_create", "Create a REAL isolated agent worktree/branch. Never changes the user's current branch.", _schema({"agent_id": STRING, "base": STRING}, ("agent_id",)), False),
        ("git_integrate", "EXPLICIT REAL Git merge into the managed integration worktree only. Never merges main or pushes. Obtain user approval before calling.", _schema({"agent_id": STRING}, ("agent_id",)), False),
    ]
    return [{"name": name, "description": description, "inputSchema": schema,
             "annotations": {"readOnlyHint": read_only, "destructiveHint": name == "git_integrate", "openWorldHint": False}}
            for name, description, schema, read_only in definitions]


def _validate(arguments, schema):
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    properties = schema["properties"]
    if set(arguments) - properties.keys():
        raise ValueError("Unknown tool argument")
    if any(key not in arguments for key in schema["required"]):
        raise ValueError("Missing required tool argument")
    types = {"string": str, "object": dict, "array": list, "integer": int, "number": (int, float)}
    for key, value in arguments.items():
        definition = properties[key]
        expected = types[definition["type"]]
        if not isinstance(value, expected) or (definition["type"] in ("integer", "number") and isinstance(value, bool)):
            raise ValueError(f"Invalid type for {key}")
        if "enum" in definition and value not in definition["enum"]:
            raise ValueError(f"Invalid value for {key}")
        if "minimum" in definition and value < definition["minimum"]:
            raise ValueError(f"Invalid value for {key}")
        if definition["type"] == "array" and any(not isinstance(item, str) for item in value):
            raise ValueError(f"Invalid items for {key}")


class MCPServer:
    def __init__(self, platform):
        self.platform = platform
        self.initialized = False
        self.negotiated = False
        self.tools = {tool["name"]: tool for tool in tool_definitions()}

    @staticmethod
    def error(request_id, code, message):
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    def handle(self, request):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return self.error(None, -32600, "Invalid JSON-RPC request")
        request_id = request.get("id")
        if "id" in request and (isinstance(request_id, bool) or not isinstance(request_id, (int, str))):
            return self.error(None, -32600, "Request id must be a string or integer")
        method, params = request["method"], request.get("params", {})
        if "id" not in request:
            if method == "notifications/initialized" and self.negotiated:
                self.initialized = True
            return None
        if not isinstance(params, dict):
            return self.error(request_id, -32602, "Params must be an object")
        result = None
        if method == "initialize":
            if self.negotiated:
                return self.error(request_id, -32600, "Already initialized")
            if not isinstance(params.get("protocolVersion"), str) or not isinstance(params.get("capabilities"), dict) or not isinstance(params.get("clientInfo"), dict):
                return self.error(request_id, -32602, "initialize requires protocolVersion, capabilities and clientInfo")
            self.negotiated = True
            result = {"protocolVersion": params["protocolVersion"] if params["protocolVersion"] in VERSIONS else VERSIONS[0],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "agentgraph-mock-control", "version": "1.0.0"},
                      "instructions": "Agent execution and cost telemetry are SIMULATION. Git tools make real local worktrees; git_integrate requires explicit user approval. No model calls, shell tools or sampling."}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return self.error(request_id, -32002, "Complete initialize and notifications/initialized first")
        elif method == "tools/list":
            if params.get("cursor"):
                return self.error(request_id, -32602, "Invalid tools cursor")
            result = {"tools": list(self.tools.values())}
        elif method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments", {})
            if not isinstance(name, str) or name not in self.tools:
                return self.error(request_id, -32602, "Unknown tool")
            try:
                _validate(arguments, self.tools[name]["inputSchema"])
            except ValueError as exc:
                return self.error(request_id, -32602, str(exc))
            try:
                data = self.call(name, arguments)
                structured = data if isinstance(data, dict) else {"result": data}
                result = {"content": [{"type": "text", "text": json.dumps(structured, ensure_ascii=False)}],
                          "structuredContent": structured, "isError": False}
            except (ValueError, LookupError, RuntimeError, OSError) as exc:
                result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
            except sqlite3.Error:
                result = {"content": [{"type": "text", "text": "Local platform storage is unavailable"}], "isError": True}
        else:
            return self.error(request_id, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def call(self, name, args):
        platform = self.platform
        if name == "state":
            return platform.state()
        if name == "events":
            return platform.events(after=args.get("after", 0))
        if name in ("create_agent", "create_session", "create_task", "upsert_catalog"):
            return getattr(platform, name)(args)
        if name == "update_agent":
            return platform.update_agent(args["agent_id"], args["data"])
        if name == "delegate":
            return platform.delegate(args["task_id"], args["data"])
        if name == "update_task":
            return platform.update_task(args["task_id"], args["data"])
        if name == "control":
            return platform.control(args["kind"], args["id"], args["action"])
        if name == "git_list":
            return platform.git.list()
        if name == "git_create":
            platform._get("agents", args["agent_id"])
            result = platform.git.create(args["agent_id"], args.get("base", "HEAD"))
            if getattr(platform, "git_audited", False) is not True:
                platform.store.save([], "git.worktree.created", {"agent_id": args["agent_id"], "simulation": False})
            return result
        if name == "git_integrate":
            result = platform.git.integrate(args["agent_id"])
            if getattr(platform, "git_audited", False) is not True:
                platform.store.save([], "git.integrated", {"agent_id": args["agent_id"], "simulation": False})
            return result
        raise ValueError("Unknown tool")


def serve(platform, input_stream=None, output_stream=None):
    input_stream = input_stream or sys.stdin
    output_stream = output_stream or sys.stdout
    server = MCPServer(platform)
    while True:
        line = input_stream.readline(MAX_MESSAGE + 1)
        if not line:
            break
        if len(line.encode("utf-8")) > MAX_MESSAGE:
            # Drain this frame without allocating the complete oversized line.
            while line and not line.endswith("\n"):
                line = input_stream.readline(MAX_MESSAGE + 1)
            response = server.error(None, -32700, "Message exceeds 1 MiB limit")
        else:
            try:
                request = json.loads(line, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid JSON number")))
                response = server.handle(request)
            except (json.JSONDecodeError, ValueError, RecursionError):
                response = server.error(None, -32700, "Invalid JSON")
            except Exception:
                # Keep stdout protocol-only; do not leak tracebacks or secrets.
                response = server.error(None, -32603, "Internal server error")
        if response is not None:
            output_stream.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            output_stream.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--repo", help="standalone mode repository (default: current directory)")
    mode.add_argument("--url", help="proxy an existing UI backend at http://127.0.0.1:PORT")
    parser.add_argument("--state-dir")
    parser.add_argument("--token-file", help="explicit backend bearer token file; required with --url")
    parser.add_argument("--timeout", type=float, default=5, help="proxy HTTP timeout in seconds (0.1–30)")
    args = parser.parse_args()
    if args.url is not None:
        if args.state_dir:
            parser.error("--state-dir belongs to standalone mode; --url shares the backend state")
        from orchestration.http_client import HTTPPlatform
        try:
            platform = HTTPPlatform(args.url, args.token_file, args.timeout)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    else:
        if args.token_file:
            parser.error("--token-file requires --url")
        from orchestration.service import Platform
        platform = Platform(args.repo or ".", state_dir=args.state_dir)
    try:
        serve(platform)
    finally:
        platform.close()


if __name__ == "__main__":
    main()

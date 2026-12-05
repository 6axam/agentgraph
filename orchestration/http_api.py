"""Versioned transport. Execution stays in Platform and the runtime boundary."""

import hmac
import json
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit
from git_reader import GitError


MAX_BODY = 1_048_576


def local_request(handler):
    """Host + Origin + Fetch Metadata guard against DNS rebinding and CSRF."""
    host = handler.headers.get("Host", "")
    try:
        parsed = urlsplit("http://" + host)
        if parsed.hostname not in ("127.0.0.1", "localhost") or parsed.username or parsed.password:
            return False
        if parsed.path or parsed.query or parsed.fragment or parsed.port != handler.server.server_port:
            return False
    except ValueError:
        return False
    origin = handler.headers.get("Origin")
    if origin is not None and origin != "http://" + host:
        return False
    return handler.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site")


def read_body(handler):
    if handler.headers.get("Transfer-Encoding"):
        raise ValueError("Transfer-Encoding is unsupported")
    if handler.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
        raise ValueError("Content-Type must be application/json")
    size = int(handler.headers.get("Content-Length", "-1"))
    if size < 0 or size > MAX_BODY:
        raise ValueError("Request body must be 0–1048576 bytes")
    def reject_constant(value):
        raise ValueError("Non-finite JSON numbers are unsupported")
    value = json.loads(handler.rfile.read(size), parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def handle(handler, method):
    """Return False only when this URL belongs to the legacy router."""
    try:
        url = urlsplit(handler.path)
    except ValueError:
        handler.send_json({"error": "Malformed request URL"}, 400)
        return True
    if not url.path.startswith("/api/v1/"):
        return False
    if not local_request(handler):
        handler.send_json({"error": "Only same-origin loopback requests are accepted"}, 403)
        return True
    platform = getattr(handler.server, "platform", None)
    if platform is None:
        handler.send_json({"error": "Orchestration is disabled"}, 503)
        return True
    try:
        if method in ("POST", "PATCH", "DELETE"):
            actual = handler.headers.get("Authorization", "")
            expected = "Bearer " + handler.server.control_token
            if not hmac.compare_digest(actual, expected):
                handler.send_json({"error": "Valid control bearer token required"}, 401)
                return True
            data = read_body(handler)
        parts = url.path.strip("/").split("/")[2:]
        result, status = None, 200
        if method == "GET":
            if parts == ["bootstrap"]:
                result = {"api_version": "v1", "simulation": True, "token": handler.server.control_token}
            elif parts == ["state"]:
                result = platform.state()
            elif parts == ["events"]:
                after = int(parse_qs(url.query).get("after", ["0"])[0])
                result = {"events": platform.events(after), "simulation": True}
            elif parts == ["events", "stream"]:
                stream(handler, platform)
                return True
            elif parts == ["git", "worktrees"]:
                result = {"worktrees": platform.git.list(), "simulation": False}
            elif len(parts) == 1 and parts[0] in ("agents", "sessions", "tasks"):
                result = {parts[0]: platform.state()[parts[0]], "simulation": True}
        elif method == "POST":
            if parts == ["agents"]:
                result, status = platform.create_agent(data), 201
            elif parts == ["sessions"]:
                result, status = platform.create_session(data), 201
            elif parts == ["tasks"]:
                result, status = platform.create_task(data), 201
            elif parts == ["catalog"]:
                result = platform.upsert_catalog(data)
            elif len(parts) == 3 and parts[0] == "tasks" and parts[2] == "delegate":
                result, status = platform.delegate(parts[1], data), 201
            elif len(parts) == 3 and parts[0] in ("agents", "sessions", "tasks"):
                if data:
                    raise ValueError("Lifecycle requests take an empty object")
                result = platform.control(*parts)
            elif parts == ["git", "worktrees"]:
                if set(data) - {"agent_id", "base"}:
                    raise ValueError("Unknown worktree fields")
                platform._get("agents", data.get("agent_id"))
                result, status = platform.git.create(data["agent_id"], data.get("base", "HEAD")), 201
                platform.store.save([], "git.worktree.created", {"agent_id": data["agent_id"], "simulation": False})
            elif parts == ["git", "integrate"]:
                if set(data) != {"agent_id"}:
                    raise ValueError("agent_id required")
                result = platform.git.integrate(data["agent_id"])
                platform.store.save([], "git.integrated", {"agent_id": data["agent_id"], "simulation": False})
        elif method == "PATCH" and len(parts) == 2:
            if parts[0] == "agents":
                result = platform.update_agent(parts[1], data)
            elif parts[0] == "tasks":
                result = platform.update_task(parts[1], data)
        elif method == "DELETE" and len(parts) == 3 and parts[:2] == ["git", "worktrees"]:
            if data:
                raise ValueError("Removal takes an empty object")
            result = platform.git.remove(parts[2])
            platform.store.save([], "git.worktree.removed", {"agent_id": parts[2], "simulation": False})
        if result is None:
            handler.send_json({"error": "Unknown v1 API endpoint"}, 404)
        else:
            handler.send_json(result, status)
    except (BrokenPipeError, ConnectionResetError):
        pass
    except LookupError as exc:
        handler.send_json({"error": str(exc)}, 404)
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError) as exc:
        handler.send_json({"error": str(exc)}, 400)
    except GitError:
        handler.send_json({"error": "Git operation refused or failed; inspect the managed worktree"}, 409)
    except (OSError, sqlite3.Error):
        handler.send_json({"error": "Local storage or Git operation unavailable"}, 503)
    return True


def stream(handler, platform):
    # Reuse the same global cap as the preserved telemetry SSE transport.
    if not handler.stream_slots.acquire(blocking=False):
        return handler.send_json({"error": "Too many event streams"}, 503)
    try:
        cursor = handler.headers.get("Last-Event-ID")
        latest = platform.store.revision()
        resync = False
        try:
            after = int(cursor) if cursor is not None else latest
            if not 0 <= after <= latest:
                raise ValueError("invalid cursor")
        except ValueError:
            after, resync = latest, True
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Connection", "keep-alive")
        handler.end_headers()
        # A reconnect with a valid cursor replays every durable event.
        if cursor is None or resync:
            handler.wfile.write(f"id: {after}\nevent: state\ndata: {{\"resync\": {str(resync).lower()}}}\n\n".encode())
            handler.wfile.flush()
        heartbeat = time.monotonic()
        while not platform.stop_event.is_set():
            records = platform.events(after)
            for event in records:
                after = event["seq"]
                payload = json.dumps(event, ensure_ascii=False)
                handler.wfile.write(f"id: {after}\nevent: state\ndata: {payload}\n\n".encode())
            if records:
                handler.wfile.flush()
            if time.monotonic() - heartbeat >= 5:
                handler.wfile.write(b": heartbeat\n\n")
                handler.wfile.flush()
                heartbeat = time.monotonic()
            platform.stop_event.wait(.25)
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        handler.stream_slots.release()

"""Loopback-only stdlib proxy for a coordinator sharing the UI's scheduler."""

import http.client
import json
import math
from pathlib import Path
import re
from urllib.parse import quote


MAX_RESPONSE = 32 * 1024 * 1024
_ORIGIN = re.compile(r"http://127\.0\.0\.1:([0-9]{1,5})/?\Z")
_TOKEN = re.compile(r"[A-Za-z0-9._~-]{1,512}\Z")


class HTTPGitProxy:
    def __init__(self, client):
        self.client = client

    def list(self):
        return self.client._request("GET", "/git/worktrees")["worktrees"]

    def create(self, agent_id, base="HEAD"):
        return self.client._request("POST", "/git/worktrees", {"agent_id": agent_id, "base": base})

    def integrate(self, agent_id):
        return self.client._request("POST", "/git/integrate", {"agent_id": agent_id})

    def remove(self, agent_id):
        return self.client._request("DELETE", "/git/worktrees/" + quote(agent_id, safe=""), {})


class HTTPPlatform:
    """Platform-shaped client. It owns no Store, workers, or scheduler.

    Uses HTTPConnection directly: no environment proxies, user-supplied hostnames,
    redirects, HTTPS downgrade, bootstrap token discovery or external hosts.
    """

    git_audited = True  # HTTP endpoints already append the durable Git events.

    def __init__(self, url, token_file, timeout=5):
        match = _ORIGIN.fullmatch(url) if isinstance(url, str) else None
        if not match or not 1 <= int(match[1]) <= 65535:
            raise ValueError("URL must be an origin http://127.0.0.1:PORT without credentials, path or query")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not .1 <= timeout <= 30:
            raise ValueError("HTTP timeout must be a finite number between 0.1 and 30 seconds")
        if not token_file:
            raise ValueError("An explicit token file is required in HTTP proxy mode")
        with Path(token_file).open(encoding="ascii") as stream:
            raw_token = stream.read(1025)
        token = raw_token.strip()
        if len(raw_token) > 1024 or not _TOKEN.fullmatch(token):
            raise ValueError("Token file must contain a single valid bearer token")
        self._token = token
        self._port = int(match[1])
        self._timeout = timeout
        self.git = HTTPGitProxy(self)

    def _request(self, method, path, data=None):
        if not path.startswith("/") or "\r" in path or "\n" in path:
            raise ValueError("Invalid API path")
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8") if data is not None else None
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=self._timeout)
        try:
            connection.request(method, "/api/v1" + path, body=body, headers=headers)
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise RuntimeError("AgentGraph HTTP redirects are refused")
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise RuntimeError("AgentGraph HTTP response exceeded 32 MiB")
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise RuntimeError("Invalid AgentGraph HTTP JSON response") from None
            if not isinstance(payload, dict):
                raise RuntimeError("Invalid AgentGraph HTTP response object")
            if response.status >= 400:
                if response.status in (401, 403):
                    raise RuntimeError("AgentGraph HTTP authentication rejected; check the explicit token file")
                message = str(payload.get("error", "AgentGraph HTTP operation failed"))[:500].replace(self._token, "[redacted]")
                if response.status == 404:
                    raise LookupError(message)
                if response.status == 400:
                    raise ValueError(message)
                raise RuntimeError(message)
            if not 200 <= response.status < 300:
                raise RuntimeError("Unexpected AgentGraph HTTP status")
            return payload
        except (OSError, http.client.HTTPException):
            raise RuntimeError("AgentGraph loopback HTTP connection unavailable or timed out") from None
        finally:
            connection.close()

    def state(self):
        return self._request("GET", "/state")

    def events(self, after=0):
        if isinstance(after, bool) or not isinstance(after, int) or after < 0:
            raise ValueError("Event cursor must be a nonnegative integer")
        return self._request("GET", "/events?after=" + str(after))["events"]

    def _get(self, kind, id):
        if kind not in ("agents", "sessions", "tasks"):
            raise ValueError("Unknown entity kind")
        for entity in self.state()[kind]:
            if entity["id"] == id:
                return entity
        raise LookupError(f"Unknown {kind}: {id}")

    def create_agent(self, data):
        return self._request("POST", "/agents", data)

    def update_agent(self, id, data):
        return self._request("PATCH", "/agents/" + quote(id, safe=""), data)

    def create_session(self, data):
        return self._request("POST", "/sessions", data)

    def create_task(self, data):
        return self._request("POST", "/tasks", data)

    def update_task(self, id, data):
        return self._request("PATCH", "/tasks/" + quote(id, safe=""), data)

    def delegate(self, task_id, data):
        return self._request("POST", "/tasks/" + quote(task_id, safe="") + "/delegate", data)

    def control(self, kind, id, action):
        if kind not in ("agents", "sessions", "tasks") or action not in ("start", "stop", "cancel", "retry"):
            raise ValueError("Unknown lifecycle operation")
        return self._request("POST", "/" + kind + "/" + quote(id, safe="") + "/" + action, {})

    def upsert_catalog(self, data):
        return self._request("POST", "/catalog", data)

    def close(self):
        pass

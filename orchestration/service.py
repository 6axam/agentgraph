"""Single-owner orchestration service, independent of HTTP and MCP transports."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import fcntl
from pathlib import Path
import threading
import uuid

from .config import configuration, mock_options, number, object_only, text
from .runtime import MockAdapter, RuntimeContext, RuntimeFailure
from .store import Store, timestamp


TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
USAGE_KEYS = ("input_tokens", "output_tokens", "cached_tokens", "cost_usd")
LIMITS = {"max_parallel": 8, "max_depth": 8, "max_agents": 256, "max_tasks": 2000, "max_sessions": 256}


def identity(prefix):
    return prefix + "-" + uuid.uuid4().hex[:16]


def usage_sum(rows):
    result = {key: sum(row.get(key, 0) for row in rows) for key in USAGE_KEYS}
    result["cost_usd"] = round(result["cost_usd"], 9)
    result["cache_hit_rate"] = result["cached_tokens"] / result["input_tokens"] if result["input_tokens"] else 0
    result["simulation"] = True
    return result


class Platform:
    def __init__(self, repo, state_dir=None, start_scheduler=True):
        self.repo = Path(repo).resolve()
        self.state_dir = Path(state_dir).resolve() if state_dir else self.repo / ".agentgraph" / "control"
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._owner = (self.state_dir / "owner.lock").open("a+")
        try:
            fcntl.flock(self._owner.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._owner.close()
            raise ValueError("State directory already has an active orchestrator; use its HTTP API") from None
        try:
            self.store = Store(self.state_dir / "state.sqlite3")
            self.lock = threading.RLock()
            self.stop_event = threading.Event()
            self._workers = {}
            self._closed = False
            self.agents, self.sessions, self.tasks = {}, {}, {}
            self.catalog = {"models": {}, "skills": {}, "mcp_servers": {}, "permission_profiles": {}}
            for kind, entity in self.store.load():
                if kind in self.catalog:
                    self.catalog[kind][entity["id"]] = entity
                elif kind in ("agents", "sessions", "tasks"):
                    getattr(self, kind)[entity["id"]] = entity
            self.runtime = MockAdapter()
            from .git_manager import GitManager
            self.git = GitManager(self.repo, self.state_dir)
            self._seed_catalog()
            self._recover()
            self.executor = ThreadPoolExecutor(max_workers=LIMITS["max_parallel"], thread_name_prefix="agentgraph-mock")
            self.scheduler = None
            if start_scheduler:
                self.scheduler = threading.Thread(target=self._schedule, name="agentgraph-scheduler", daemon=True)
                self.scheduler.start()
        except BaseException:
            self._owner.close()
            raise

    def _seed_catalog(self):
        defaults = {
            "models": [{"id": "mock-engineer", "name": "Mock Engineer", "runtime": "mock", "simulation": True,
                        "description": "SIMULATION: synthetic tokens and invented tariffs; no provider"}],
            "skills": [{"id": "engineering", "name": "Engineering SKILL.md", "content": "# SKILL.md\nPlan, implement, test, and report. SIMULATION only."}],
            "mcp_servers": [{"id": "coordinator", "name": "AgentGraph coordinator", "transport": "stdio", "enabled": False,
                            "description": "Declarative reference only; no external MCP process is launched"}],
            "permission_profiles": [{"id": "mock-isolated", "name": "Mock isolated", "network": False, "shell": False, "write": False}],
        }
        for kind, items in defaults.items():
            for item in items:
                if item["id"] not in self.catalog[kind]:
                    self.upsert_catalog({"kind": kind, "item": item})

    def _persist(self, changes, event_type, **data):
        return self.store.save(changes, event_type, data)

    def _recover(self):
        changes = []
        for task in self.tasks.values():
            if task["status"] == "running":
                # Charge the conservative reservation: an interrupted real runtime
                # might already have consumed it. Never silently replay execution.
                task["usage"] = usage_sum([task.get("usage", {}), task.get("reservation", {})])
                task.update(status="interrupted", error="SIMULATION: orchestrator restarted; explicit retry required", reservation={}, updated_at=timestamp())
                changes.append(("tasks", task))
        for session in self.sessions.values():
            if session["status"] == "running":
                session["status"] = "stopped"
                changes.append(("sessions", session))
        for agent in self.agents.values():
            if agent["status"] == "running":
                agent["status"] = "idle"
                changes.append(("agents", agent))
        if changes:
            self._persist(changes, "recovery", message="SIMULATION: active execution interrupted; sessions stopped")

    def _get(self, kind, id):
        try:
            return getattr(self, kind)[id]
        except (KeyError, TypeError):
            raise LookupError(f"Unknown {kind}: {id}") from None

    def _ensure_open(self):
        if self._closed:
            raise ValueError("Orchestrator is closed")
        if getattr(self, "_scheduler_error", None):
            raise ValueError("Scheduler stopped after an internal error; restart the orchestrator")

    def create_agent(self, data):
        object_only(data, ("name", "config", "parent_id"), "agent")
        with self.lock:
            self._ensure_open()
            if len(self.agents) >= LIMITS["max_agents"]:
                raise ValueError("Agent limit reached")
            parent_id = data.get("parent_id")
            config = configuration(data.get("config"))
            if parent_id:
                parent = self._get("agents", parent_id)
                depth = 1
                while parent.get("parent_id"):
                    depth += 1
                    parent = self.agents[parent["parent_id"]]
                if depth > LIMITS["max_depth"]:
                    raise ValueError("Agent hierarchy depth limit reached")
            self._validate_references(config)
            agent = {"id": identity("agent"), "name": text(data.get("name", "Engineer"), "agent name", 120),
                     "parent_id": parent_id, "config": config, "status": "idle", "simulation": True, "created_at": timestamp()}
            self._persist([("agents", agent)], "agent.created", agent_id=agent["id"])
            self.agents[agent["id"]] = agent
            return deepcopy(agent)

    def _validate_references(self, config):
        if config["model"] not in self.catalog["models"]:
            raise ValueError("Model is not registered in the simulation catalog")
        for key, catalog in (("skills", "skills"), ("mcp_servers", "mcp_servers")):
            if any(id not in self.catalog[catalog] for id in config[key]):
                raise ValueError(f"Unknown reference in {key}")

    def update_agent(self, id, data):
        object_only(data, ("name", "config"), "agent update")
        with self.lock:
            self._ensure_open()
            agent = self._get("agents", id)
            if any(t["agent_id"] == id and t["status"] == "running" for t in self.tasks.values()):
                raise ValueError("Stop the agent before editing its configuration")
            changed = deepcopy(agent)
            if "name" in data:
                changed["name"] = text(data["name"], "agent name", 120)
            changed["config"] = configuration(data.get("config"), agent["config"])
            self._validate_references(changed["config"])
            self._persist([("agents", changed)], "agent.updated", agent_id=id)
            self.agents[id] = changed
            return deepcopy(changed)

    def create_session(self, data):
        object_only(data, ("name", "max_depth", "max_parallel", "budget_usd"), "session")
        with self.lock:
            self._ensure_open()
            if len(self.sessions) >= LIMITS["max_sessions"]:
                raise ValueError("Session limit reached")
            session = {"id": identity("session"), "name": text(data.get("name", "Engineering session"), "session name", 120),
                       "status": "stopped", "max_depth": number(data.get("max_depth", 3), "max_depth", 0, 8, True),
                       "max_parallel": number(data.get("max_parallel", 3), "max_parallel", 1, 8, True),
                       "budget_usd": number(data.get("budget_usd", 1.0), "session budget", 0, 10000),
                       "simulation": True, "created_at": timestamp()}
            self._persist([("sessions", session)], "session.created", session_id=session["id"])
            self.sessions[session["id"]] = session
            return deepcopy(session)

    def create_task(self, data):
        object_only(data, ("session_id", "agent_id", "title", "depends_on", "parent_id", "mock"), "task")
        with self.lock:
            self._ensure_open()
            if len(self.tasks) >= LIMITS["max_tasks"]:
                raise ValueError("Task limit reached")
            session = self._get("sessions", data.get("session_id"))
            if session["status"] == "cancelled":
                raise ValueError("Cannot add tasks to a cancelled session")
            agent = self._get("agents", data.get("agent_id"))
            parent = self._get("tasks", data["parent_id"]) if data.get("parent_id") else None
            if parent and parent["session_id"] != session["id"]:
                raise ValueError("Parent must belong to the same session")
            depth = parent["depth"] + 1 if parent else 0
            if depth > session["max_depth"]:
                raise ValueError("Session delegation depth limit reached")
            depends = self._dependencies(data.get("depends_on", []), session["id"])
            task = {"id": identity("task"), "session_id": session["id"], "agent_id": agent["id"],
                    "title": text(data.get("title"), "task title", 500), "depends_on": depends,
                    "parent_id": parent["id"] if parent else None, "depth": depth, "attempt": 0,
                    "status": "queued", "mock": mock_options(data.get("mock")), "usage": {}, "reservation": {},
                    "result": None, "error": None, "simulation": True, "created_at": timestamp(), "updated_at": timestamp()}
            changes = [("tasks", task)]
            if session["status"] == "completed":
                session["status"] = "stopped"
                changes.append(("sessions", session))
            self._persist(changes, "task.created", task_id=task["id"], session_id=session["id"])
            self.tasks[task["id"]] = task
            return deepcopy(task)

    def _dependencies(self, ids, session_id):
        if not isinstance(ids, list) or len(ids) > 64 or any(not isinstance(id, str) for id in ids):
            raise ValueError("depends_on must contain at most 64 task IDs")
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate dependency")
        for id in ids:
            if self._get("tasks", id)["session_id"] != session_id:
                raise ValueError("Dependencies must belong to the same session")
        return list(ids)

    def update_task(self, id, data):
        object_only(data, ("title", "depends_on", "mock"), "task update")
        with self.lock:
            self._ensure_open()
            task = self._get("tasks", id)
            if task["status"] not in ("queued", "blocked", "stopped") or id in self._workers:
                raise ValueError("Only pending or stopped tasks can be edited")
            changed = deepcopy(task)
            if "title" in data:
                changed["title"] = text(data["title"], "title", 500)
            if "mock" in data:
                changed["mock"] = mock_options(data["mock"])
            if "depends_on" in data:
                changed["depends_on"] = self._dependencies(data["depends_on"], task["session_id"])
                stack = list(changed["depends_on"])
                visited = set()
                while stack:
                    node = stack.pop()
                    if node == id:
                        raise ValueError("Dependency would create a cycle")
                    if node not in visited:
                        visited.add(node)
                        stack.extend(self.tasks[node]["depends_on"])
            self._persist([("tasks", changed)], "task.updated", task_id=id)
            self.tasks[id] = changed
            return deepcopy(changed)

    def delegate(self, task_id, data):
        with self.lock:
            self._ensure_open()
            parent = self._get("tasks", task_id)
            agent, task = self._prepare_delegation(parent, data)
            changes = [("tasks", task)] + ([("agents", agent)] if agent else [])
            session = self.sessions[parent["session_id"]]
            if session["status"] == "completed":
                session = {**session, "status": "stopped"}
                changes.append(("sessions", session))
            self._persist(changes, "task.delegated", task_id=task["id"], parent_id=task_id,
                          agent_id=task["agent_id"])
            self.tasks[task["id"]] = task
            self.sessions[session["id"]] = session
            if agent:
                self.agents[agent["id"]] = agent
            return deepcopy(task)

    def _prepare_delegation(self, parent, data, extra_agents=0, extra_tasks=0):
        """Build without writes so completion + ALL children commit atomically."""
        object_only(data, ("title", "agent_id", "mock", "depends_on"), "delegation")
        session = self.sessions[parent["session_id"]]
        if parent["status"] in ("cancelled", "failed", "interrupted", "stopped") or session["status"] == "cancelled":
            raise ValueError("Cannot delegate from an inactive task or session")
        if parent["depth"] >= session["max_depth"]:
            raise ValueError("Session delegation depth limit reached")
        title = text(data.get("title"), "delegated title", 500)
        options = mock_options(data.get("mock"))
        depends = self._dependencies(data.get("depends_on", []), session["id"])
        if len(self.tasks) + extra_tasks >= LIMITS["max_tasks"]:
            raise ValueError("Task limit reached")
        new_agent = None
        if data.get("agent_id"):
            assigned = self._get("agents", data["agent_id"])
        else:
            if len(self.agents) + extra_agents >= LIMITS["max_agents"]:
                raise ValueError("Agent limit reached")
            origin = self.agents[parent["agent_id"]]
            ancestor, depth = origin, 1
            while ancestor.get("parent_id"):
                depth += 1
                ancestor = self.agents[ancestor["parent_id"]]
            if depth > LIMITS["max_depth"]:
                raise ValueError("Agent hierarchy depth limit reached")
            new_agent = {"id": identity("agent"), "name": title[:120], "parent_id": origin["id"],
                         "config": deepcopy(origin["config"]), "status": "idle", "simulation": True, "created_at": timestamp()}
            assigned = new_agent
        task = {"id": identity("task"), "session_id": session["id"], "agent_id": assigned["id"],
                "title": title, "depends_on": depends, "parent_id": parent["id"], "depth": parent["depth"] + 1,
                "attempt": 0, "status": "queued", "mock": options, "usage": {}, "reservation": {},
                "result": None, "error": None, "simulation": True, "created_at": timestamp(), "updated_at": timestamp()}
        return new_agent, task

    def upsert_catalog(self, data):
        object_only(data, ("kind", "item"), "catalog entry")
        kind, item = data.get("kind"), deepcopy(data.get("item"))
        if not isinstance(kind, str) or kind not in self.catalog or not isinstance(item, dict):
            raise ValueError("Unknown catalog kind or invalid item")
        text(item.get("id"), "catalog id", 120)
        text(item.get("name", item["id"]), "catalog name", 120)
        if len(str(item)) > 40000:
            raise ValueError("Catalog entry too large")
        if kind == "models":
            item["runtime"] = "mock"
        if kind == "mcp_servers":
            item["enabled"] = False
        if kind == "permission_profiles":
            for permission in ("network", "shell", "write"):
                if item.get(permission, False) is not False:
                    raise ValueError("Only isolated permission profiles are enabled")
                item[permission] = False
        item["simulation"] = True
        with self.lock:
            self._ensure_open()
            if len(self.catalog[kind]) >= 256 and item["id"] not in self.catalog[kind]:
                raise ValueError("Catalog limit reached")
            self._persist([(kind, item)], "catalog.updated", kind=kind, id=item["id"])
            self.catalog[kind][item["id"]] = item
        return deepcopy(item)

    def control(self, kind, id, action):
        if kind not in ("agents", "sessions", "tasks") or action not in ("start", "stop", "cancel", "retry"):
            raise ValueError("Unknown lifecycle operation")
        with self.lock:
            self._ensure_open()
            entity = self._get(kind, id)
            affected = [entity] if kind == "tasks" else [t for t in self.tasks.values() if t["agent_id" if kind == "agents" else "session_id"] == id]
            controlled_agents = [entity] if kind == "agents" else []
            if kind == "agents" and action in ("stop", "cancel"):
                ids = {id}
                for _ in range(LIMITS["max_depth"] + 1):
                    ids.update(a["id"] for a in self.agents.values() if a.get("parent_id") in ids)
                controlled_agents = [a for a in self.agents.values() if a["id"] in ids]
                affected = [t for t in self.tasks.values() if t["agent_id"] in ids]
            if action == "retry" and any(t["id"] in self._workers for t in affected):
                raise ValueError("Wait for the previous execution to stop before retrying")
            if action == "start" and entity["status"] in TERMINAL:
                raise ValueError("Use retry for a finished entity")
            if kind == "tasks" and action == "start":
                session = self.sessions[entity["session_id"]]
                if session["status"] == "cancelled":
                    raise ValueError("Retry the cancelled session first")
                if self.agents[entity["agent_id"]]["status"] in ("stopped", "cancelled"):
                    raise ValueError("Start or retry the assigned agent first")
            changes = []
            if action in ("stop", "cancel"):
                # Cancellation of a parent also cancels recursive children.
                if kind == "tasks" and action == "cancel":
                    ids = {id}
                    for _ in range(LIMITS["max_depth"] + 1):
                        ids.update(t["id"] for t in self.tasks.values() if t.get("parent_id") in ids)
                    affected = [t for t in self.tasks.values() if t["id"] in ids]
                for task in affected:
                    if task["status"] not in TERMINAL:
                        task["status"] = "cancelled" if action == "cancel" else "stopped"
                        task["updated_at"] = timestamp()
                        changes.append(("tasks", task))
                        if task["id"] in self._workers:
                            self._workers[task["id"]].set()
                if kind != "tasks":
                    entity["status"] = "cancelled" if action == "cancel" else "stopped"
                    changes.append((kind, entity))
                for child in controlled_agents:
                    if child is not entity:
                        child["status"] = "cancelled" if action == "cancel" else "stopped"
                        changes.append(("agents", child))
            else:
                for task in affected:
                    reset = task["status"] in ("failed", "cancelled", "interrupted", "stopped") if action == "retry" else task["status"] == "stopped"
                    if reset or (kind == "tasks" and task["status"] == "completed" and action == "retry"):
                        task.update(status="queued", error=None, result=None, updated_at=timestamp())
                        changes.append(("tasks", task))
                if kind == "tasks":
                    session = self.sessions[entity["session_id"]]
                    session["status"] = "running"
                    changes.append(("sessions", session))
                else:
                    entity["status"] = "idle" if kind == "agents" else "running"
                    changes.append((kind, entity))
            self._persist(changes, f"{kind[:-1]}.{action}", id=id)
            return deepcopy(entity)

    def _context(self, task):
        return RuntimeContext(deepcopy(task), deepcopy(self.agents[task["agent_id"]]["config"]))

    def _budget_error(self, task, estimate):
        agent = self.agents[task["agent_id"]]
        session = self.sessions[task["session_id"]]
        same_agent = [t for t in self.tasks.values() if t["agent_id"] == task["agent_id"]]
        same_session = [t for t in self.tasks.values() if t["session_id"] == task["session_id"]]
        agent_usage = usage_sum([v for t in same_agent for v in (t["usage"], t["reservation"])])
        session_usage = usage_sum([v for t in same_session for v in (t["usage"], t["reservation"])])
        budget = agent["config"]["budget"]
        if agent_usage["input_tokens"] + agent_usage["output_tokens"] + estimate["input_tokens"] + estimate["output_tokens"] > budget["max_tokens"]:
            return "SIMULATION: agent token budget exhausted"
        if agent_usage["cost_usd"] + estimate["cost_usd"] > budget["max_cost_usd"]:
            return "SIMULATION: agent cost budget exhausted"
        if session_usage["cost_usd"] + estimate["cost_usd"] > session["budget_usd"]:
            return "SIMULATION: session cost budget exhausted"
        return None

    def tick(self):
        """One deterministic scheduling pass; exposed for tests and embedded use."""
        with self.lock:
            if self._closed or self.stop_event.is_set():
                return
            for task in self.tasks.values():
                if task["status"] not in ("queued", "blocked"):
                    continue
                dependencies = [self.tasks[id]["status"] for id in task["depends_on"]]
                blocked = any(status in ("failed", "cancelled", "interrupted", "blocked") for status in dependencies)
                desired = "blocked" if blocked else "queued"
                if task["status"] != desired:
                    task.update(status=desired, error="SIMULATION: dependency did not complete" if blocked else None)
                    self._persist([("tasks", task)], "task.dependency", task_id=task["id"], status=desired)
                if blocked or any(status != "completed" for status in dependencies):
                    continue
                session = self.sessions[task["session_id"]]
                agent = self.agents[task["agent_id"]]
                if session["status"] != "running" or agent["status"] in ("stopped", "cancelled"):
                    continue
                if task["id"] in self._workers or len(self._workers) >= LIMITS["max_parallel"]:
                    continue
                active = [self.tasks[id] for id in self._workers]
                if sum(t["session_id"] == session["id"] for t in active) >= session["max_parallel"]:
                    continue
                if sum(t["agent_id"] == agent["id"] for t in active) >= agent["config"]["resources"]["max_parallel"]:
                    continue
                context = self._context(task)
                estimate = self.runtime.estimate(context)
                error = self._budget_error(task, estimate)
                if error:
                    task.update(status="failed", error=error, updated_at=timestamp())
                    self._persist([("tasks", task)], "task.failed", task_id=task["id"], message=error)
                    continue
                task.update(status="running", attempt=task["attempt"] + 1, reservation=estimate, error=None,
                            started_at=timestamp(), updated_at=timestamp())
                agent["status"] = "running"
                self._persist([("tasks", task), ("agents", agent)], "task.started", task_id=task["id"], attempt=task["attempt"])
                cancel = threading.Event()
                self._workers[task["id"]] = cancel
                self.executor.submit(self._execute_guarded, task["id"], self._context(task), cancel)
            for session in self.sessions.values():
                tasks = [t for t in self.tasks.values() if t["session_id"] == session["id"]]
                if session["status"] == "running" and tasks and all(t["status"] == "completed" for t in tasks):
                    session["status"] = "completed"
                    self._persist([("sessions", session)], "session.completed", session_id=session["id"])
                elif (session["status"] == "running" and tasks
                      and all(t["status"] in TERMINAL | {"blocked"} for t in tasks)
                      and not any(self.tasks[id]["session_id"] == session["id"] for id in self._workers)):
                    session["status"] = "failed"
                    self._persist([("sessions", session)], "session.failed", session_id=session["id"],
                                  message="SIMULATION: session requires explicit retry or task repair")

    def _schedule(self):
        while not self.stop_event.wait(.05):
            try:
                self.tick()
            except Exception as exc:
                self._fail_closed(exc)

    def _fail_closed(self, exc):
        # No further admissions or management mutations after storage failure.
        with self.lock:
            self._scheduler_error = f"Scheduler stopped: {type(exc).__name__}: {exc}"
            for cancel in self._workers.values():
                cancel.set()
            self.stop_event.set()

    def _execute_guarded(self, task_id, context, cancel):
        try:
            self._execute(task_id, context, cancel)
        except Exception as exc:
            self._fail_closed(exc)

    def _execute(self, task_id, context, cancel):
        def log(message):
            with self.lock:
                self._persist([], "runtime.log", task_id=task_id, message=message)
        result, error, delegates = None, None, []
        status, usage = "completed", context.task["reservation"]
        try:
            output = self.runtime.run(context, cancel, log)
            result, usage, delegates = output["result"], output["usage"], output["delegates"]
        except RuntimeFailure as exc:
            status, error, usage = exc.status, str(exc), exc.usage
        except Exception as exc:
            status, error = "failed", f"SIMULATION: runtime failure ({type(exc).__name__})"
        with self.lock:
            task = deepcopy(self.tasks[task_id])
            # stop/cancel wins even if execution finished during the request.
            if task["status"] == "running":
                task.update(status=status, error=error, result=result)
            task["usage"] = usage_sum([task["usage"], usage])
            task.update(reservation={}, updated_at=timestamp(), finished_at=timestamp())
            agent = deepcopy(self.agents[task["agent_id"]])
            if agent["status"] == "running" and not any(self.tasks[id]["agent_id"] == agent["id"] for id in self._workers if id != task_id):
                agent["status"] = "idle"
            children, child_agents = [], []
            if task["status"] == "completed":
                for spec in delegates:
                    try:
                        child_agent, child = self._prepare_delegation(task, spec, len(child_agents), len(children))
                        children.append(child)
                        if child_agent:
                            child_agents.append(child_agent)
                    except (ValueError, LookupError) as exc:
                        task.update(status="failed", error=f"SIMULATION: delegation rejected: {exc}")
                        children, child_agents = [], []
                        break
            changes = [("tasks", task), ("agents", agent)] + [("tasks", child) for child in children] + [("agents", child) for child in child_agents]
            # A restart can see interrupted parent OR a completed parent with
            # every child. There is no completed-parent/missing-child window.
            self._persist(changes, "task.finished", task_id=task_id, status=task["status"],
                          message=task["error"] or task["result"], delegated_task_ids=[child["id"] for child in children])
            self.tasks[task_id] = task
            self.agents[agent["id"]] = agent
            self._workers.pop(task_id, None)
            self.tasks.update({child["id"]: child for child in children})
            self.agents.update({child["id"]: child for child in child_agents})

    def events(self, after=0):
        number(after, "event cursor", 0, 2**63 - 1, True)
        return self.store.events(after)

    def state(self):
        with self.lock:
            metrics = usage_sum([t["usage"] for t in self.tasks.values()])
            metrics.update(running_tasks=len(self._workers), total_tasks=len(self.tasks),
                           reserved=usage_sum([t["reservation"] for t in self.tasks.values()]),
                           declared_memory_mb=sum(self.agents[self.tasks[id]["agent_id"]]["config"]["resources"]["memory_mb"] for id in self._workers),
                           memory_enforced=False, global_parallelism=LIMITS["max_parallel"])
            return deepcopy({"api_version": "v1", "simulation": True, "agents": list(self.agents.values()),
                             "sessions": list(self.sessions.values()), "tasks": list(self.tasks.values()),
                             "catalog": {kind: list(items.values()) for kind, items in self.catalog.items()},
                             "events": self.store.latest_events(), "revision": self.store.revision(),
                             "metrics": metrics, "limits": LIMITS, "scheduler_error": getattr(self, "_scheduler_error", None)})

    def close(self):
        with self.lock:
            if self._closed:
                return
            self._closed = True
            self.stop_event.set()
            for cancel in self._workers.values():
                cancel.set()
        if self.scheduler:
            self.scheduler.join(timeout=2)
        self.executor.shutdown(wait=True, cancel_futures=False)
        with self.lock:
            try:
                self._recover()
                self._workers.clear()
            finally:
                fcntl.flock(self._owner.fileno(), fcntl.LOCK_UN)
                self._owner.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

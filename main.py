#!/usr/bin/env python3
"""
Agent Task Rework Router with SLA Escalation (STEPS 1, 3, 5)

A comprehensive coordination tool that:
- Accepts task state events via REST API
- Detects stuck tasks and repeated failures
- Routes failures to appropriate rework actions
- Tracks SLAs and maintains audit logs
- Provides statistics and suggestions via API

Usage:
    python3 main.py --help
    python3 main.py serve    # Start REST API server on port 8080
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from enum import Enum
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional

# ============================================================================
# Enums and Data Classes
# ============================================================================

class TaskState(str, Enum):
    """Current state of a task."""
    QUEUED = "queued"
    RUNNING = "running"
    FAILED = "failed"
    STUCK = "stuck"
    COMPLETED = "completed"


class FailureCategory(str, Enum):
    """Category of failure for routing decisions."""
    TIMEOUT = "timeout"
    NETWORK = "network"
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    VALIDATION = "validation"
    LOGIC_DRIFT = "logic_drift"
    PROMPT_DRIFT = "prompt_drift"
    INTEGRATION_GAP = "integration_gap"
    UNKNOWN = "unknown"


class ReworkRoute(str, Enum):
    """Deterministic rework actions."""
    RETRY_SAFER = "retry_safer"
    SWAP_TOOL = "swap_tool"
    RUN_INTEGRATION_GAP = "run_integration_gap"
    RUN_LOGIC_DRIFT = "run_logic_drift"
    RUN_PROMPT_DRIFT = "run_prompt_drift"
    ESCALATE_HUMAN = "escalate_human"
    NO_ACTION = "no_action"


@dataclass
class FailureSignal:
    """Describes a failure event."""
    error_code: str
    exit_code: Optional[int] = None
    category: FailureCategory = FailureCategory.UNKNOWN
    message: str = ""
    trace_hash: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskInfo:
    """Information about a task for routing decisions."""
    task_id: str
    state: TaskState
    task_type: str
    current_tool: Optional[str] = None
    last_heartbeat: Optional[datetime] = None
    failure_signals: list[FailureSignal] = field(default_factory=list)
    rework_attempts: int = 0
    capabilities_required: list[str] = field(default_factory=list)
    stuck_threshold_hours: int = 12
    sla_deadline: Optional[datetime] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def is_stuck(self) -> bool:
        """Check if task has exceeded the stuck threshold."""
        if not self.last_heartbeat:
            return False
        threshold = timedelta(hours=self.stuck_threshold_hours)
        return datetime.now(timezone.utc) - self.last_heartbeat > threshold

    @property
    def is_sla_breached(self) -> bool:
        """Check if SLA deadline has been missed."""
        if not self.sla_deadline:
            return False
        return datetime.now(timezone.utc) > self.sla_deadline


@dataclass
class ReworkAction:
    """Recommended rework action for a task."""
    route: ReworkRoute
    reason: str
    suggested_params: dict[str, Any] = field(default_factory=dict)
    priority: int = 1
    eta_seconds: Optional[int] = None
    requires_human: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "route": self.route.value,
            "reason": self.reason,
            "suggested_params": self.suggested_params,
            "priority": self.priority,
            "eta_seconds": self.eta_seconds,
            "requires_human": self.requires_human,
        }


@dataclass
class AuditEntry:
    """An entry in the audit log."""
    timestamp: datetime
    task_id: str
    action: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "task_id": self.task_id,
            "action": self.action,
            "details": self.details,
        }


# ============================================================================
# Simple Tool Registry
# ============================================================================

class SimpleToolRegistry:
    """Minimal tool registry for swap-tool routing."""

    def __init__(self) -> None:
        self._tools: dict[str, dict[str, Any]] = {}

    def register(self, name: str, capabilities: list[str]) -> None:
        """Register a tool with its capabilities."""
        self._tools[name] = {"name": name, "capabilities": capabilities}

    def find_alternative(self, current_tool: str, required_capabilities: list[str]) -> Optional[str]:
        """Find an alternative tool that provides the required capabilities."""
        if current_tool not in self._tools:
            return None

        required_set = set(required_capabilities)
        best_match = None
        best_score = -1

        for name, info in self._tools.items():
            if name == current_tool:
                continue
            tool_caps = set(info["capabilities"])
            score = len(required_set & tool_caps) / len(required_set) if required_set else 0
            if score > best_score:
                best_score = score
                best_match = name

        return best_match if best_score > 0.5 else None


# ============================================================================
# Rework Router (from STEP 3)
# ============================================================================

class ReworkRouter:
    """Determines the appropriate rework action for stuck or failing agent tasks."""

    def __init__(
        self,
        stuck_threshold_hours: int = 12,
        max_rework_attempts: int = 3,
    ) -> None:
        self.stuck_threshold_hours = stuck_threshold_hours
        self.max_rework_attempts = max_rework_attempts
        self.tool_registry = SimpleToolRegistry()
        self._bootstrap_tools()

    def _bootstrap_tools(self) -> None:
        """Register common tools for swap-tool routing."""
        self.tool_registry.register("web_search", ["search", "lookup", "retrieve", "web"])
        self.tool_registry.register("code_executor", ["execute", "run", "code", "python", "sandbox"])
        self.tool_registry.register("file_reader", ["file", "read", "parse", "csv", "json"])
        self.tool_registry.register("calculator", ["math", "arithmetic", "computation", "percent"])
        self.tool_registry.register("database_query", ["sql", "database", "query", "data"])
        self.tool_registry.register("summarizer", ["summarize", "tldr", "extract", "nlp"])
        self.tool_registry.register("search_api", ["search", "lookup", "retrieve", "api", "web"])
        self.tool_registry.register("python_sandbox", ["execute", "run", "code", "python", "sandbox", "safe"])
        self.tool_registry.register("text_summarizer", ["summarize", "tldr", "extract", "nlp", "text", "document"])

    def suggest(self, task: TaskInfo) -> ReworkAction:
        """Determine the recommended rework action for a task."""
        if task.rework_attempts >= self.max_rework_attempts:
            return ReworkAction(
                route=ReworkRoute.ESCALATE_HUMAN,
                reason=f"Maximum rework attempts ({self.max_rework_attempts}) exceeded",
                priority=1,
                requires_human=True,
            )

        if task.state == TaskState.RUNNING and task.is_stuck:
            return self._handle_stuck(task)

        if task.state == TaskState.FAILED:
            return self._handle_failed(task)

        return ReworkAction(
            route=ReworkRoute.NO_ACTION,
            reason=f"Task state '{task.state.value}' does not require rework",
            priority=5,
        )

    def _handle_stuck(self, task: TaskInfo) -> ReworkAction:
        """Determine action for stuck tasks."""
        if task.current_tool and self._is_slow_tool(task.current_tool):
            return ReworkAction(
                route=ReworkRoute.RETRY_SAFER,
                reason="Task using slow tool; retry with increased timeout",
                suggested_params={
                    "timeout_multiplier": 2.0,
                    "reduce_concurrency": True,
                },
                priority=2,
                eta_seconds=1800,
            )

        return ReworkAction(
            route=ReworkRoute.ESCALATE_HUMAN,
            reason="Task stuck without clear failure - requires human investigation",
            priority=1,
            requires_human=True,
        )

    def _handle_failed(self, task: TaskInfo) -> ReworkAction:
        """Determine action for failed tasks based on failure category."""
        if not task.failure_signals:
            return ReworkAction(
                route=ReworkRoute.ESCALATE_HUMAN,
                reason="Failed but no failure signal captured - requires manual diagnosis",
                priority=1,
                requires_human=True,
            )

        latest_failure = task.failure_signals[-1]
        category = latest_failure.category

        route_map: dict[FailureCategory, tuple[ReworkRoute, dict[str, Any], str, int]] = {
            FailureCategory.TIMEOUT: (
                ReworkRoute.RETRY_SAFER,
                {"timeout_multiplier": 1.5, "add_heartbeat_check": True},
                "Timeout detected; retry with longer timeout",
                600,
            ),
            FailureCategory.NETWORK: (
                ReworkRoute.RETRY_SAFER,
                {"retry_count": 3, "backoff_ms": 5000, "use_fallback_endpoint": True},
                "Network failure; retry with exponential backoff",
                300,
            ),
            FailureCategory.RATE_LIMIT: (
                ReworkRoute.RETRY_SAFER,
                {"retry_after_seconds": 60, "reduce_rate": True},
                "Rate limited; retry after delay",
                120,
            ),
            FailureCategory.AUTH: (
                ReworkRoute.ESCALATE_HUMAN,
                {},
                "Authentication failure requires credential review",
                60,
            ),
            FailureCategory.VALIDATION: (
                ReworkRoute.RETRY_SAFER,
                {"strict_validation": False, "add_prevalidation": True},
                "Validation error; retry with permissive validation",
                300,
            ),
            FailureCategory.INTEGRATION_GAP: (
                ReworkRoute.RUN_INTEGRATION_GAP,
                {"validate_dependencies": True, "check_api_contracts": True},
                "Integration gap; run validator before retry",
                600,
            ),
            FailureCategory.LOGIC_DRIFT: (
                ReworkRoute.RUN_LOGIC_DRIFT,
                {"compare_traces": True, "baseline_trace": latest_failure.trace_hash},
                "Logic drift; run drift analysis",
                900,
            ),
            FailureCategory.PROMPT_DRIFT: (
                ReworkRoute.RUN_PROMPT_DRIFT,
                {"analyze_prompt_evolution": True},
                "Prompt drift; analyze prompt changes",
                600,
            ),
        }

        if category in route_map:
            route, params, reason, eta = route_map[category]
            return ReworkAction(
                route=route,
                reason=reason,
                suggested_params=params,
                priority=self._get_priority_for_category(category),
                eta_seconds=eta,
                requires_human=route == ReworkRoute.ESCALATE_HUMAN,
            )

        if task.current_tool and task.capabilities_required:
            alt = self.tool_registry.find_alternative(
                task.current_tool, task.capabilities_required
            )
            if alt:
                return ReworkAction(
                    route=ReworkRoute.SWAP_TOOL,
                    reason=f"No specific handler; alternative tool '{alt}' available",
                    suggested_params={"new_tool": alt, "retain_state": True},
                    priority=3,
                    eta_seconds=300,
                )

        return ReworkAction(
            route=ReworkRoute.ESCALATE_HUMAN,
            reason=f"Unhandled failure category: {category.value}",
            priority=1,
            requires_human=True,
        )

    @staticmethod
    def _is_slow_tool(tool_name: str) -> bool:
        """Check if a tool typically requires longer timeouts."""
        slow_tools = {"web_search", "database_query", "code_executor", "file_reader"}
        return tool_name in slow_tools

    @staticmethod
    def _get_priority_for_category(category: FailureCategory) -> int:
        """Return priority (1=highest, 5=lowest) for category."""
        priorities = {
            FailureCategory.AUTH: 1,
            FailureCategory.INTEGRATION_GAP: 2,
            FailureCategory.LOGIC_DRIFT: 2,
            FailureCategory.PROMPT_DRIFT: 2,
            FailureCategory.VALIDATION: 3,
            FailureCategory.NETWORK: 3,
            FailureCategory.TIMEOUT: 4,
            FailureCategory.RATE_LIMIT: 4,
            FailureCategory.UNKNOWN: 1,
        }
        return priorities.get(category, 3)


def create_router(config: Optional[dict[str, Any]] = None) -> ReworkRouter:
    """Create a ReworkRouter with configuration."""
    config = config or {}
    return ReworkRouter(
        stuck_threshold_hours=config.get("stuck_threshold_hours", 12),
        max_rework_attempts=config.get("max_rework_attempts", 3),
    )


def load_task_from_dict(data: dict[str, Any]) -> TaskInfo:
    """Deserialize a task from dictionary data."""
    start_time = None
    if data.get("last_heartbeat"):
        start_time = datetime.fromisoformat(data["last_heartbeat"].replace("Z", "+00:00"))

    sla_deadline = None
    if data.get("sla_deadline"):
        sla_deadline = datetime.fromisoformat(data["sla_deadline"].replace("Z", "+00:00"))

    failure_signals = []
    for fs_data in data.get("failure_signals", []):
        fs = FailureSignal(
            error_code=fs_data["error_code"],
            exit_code=fs_data.get("exit_code"),
            category=FailureCategory(fs_data.get("category", "unknown")),
            message=fs_data.get("message", ""),
            trace_hash=fs_data.get("trace_hash"),
            metadata=fs_data.get("metadata", {}),
        )
        failure_signals.append(fs)

    return TaskInfo(
        task_id=data["task_id"],
        state=TaskState(data["state"]),
        task_type=data.get("task_type", ""),
        current_tool=data.get("current_tool"),
        last_heartbeat=start_time,
        failure_signals=failure_signals,
        rework_attempts=data.get("rework_attempts", 0),
        capabilities_required=data.get("capabilities_required", []),
        stuck_threshold_hours=data.get("stuck_threshold_hours", 12),
        sla_deadline=sla_deadline,
    )


# ============================================================================
# SLA Tracker (from STEP 5)
# ============================================================================

class SLATracker:
    """Tracks task SLAs and detects breaches."""

    def __init__(self) -> None:
        self._tasks: dict[str, dict[str, Any]] = {}
        self._audit_log: list[AuditEntry] = []
        self._lock = threading.RLock()

    def add_task(self, task_id: str, task_type: str, deadline_minutes: int = 60) -> str:
        """Add a task with SLA deadline."""
        with self._lock:
            deadline = datetime.now(timezone.utc) + timedelta(minutes=deadline_minutes)
            self._tasks[task_id] = {
                "task_id": task_id,
                "task_type": task_type,
                "deadline": deadline,
                "created_at": datetime.now(timezone.utc),
                "status": "pending",
            }
            self._add_audit(task_id, "sla_created", {"deadline_minutes": deadline_minutes})
            return task_id

    def update_task_status(self, task_id: str, status: str) -> bool:
        """Update task status and record in audit log."""
        with self._lock:
            if task_id not in self._tasks:
                return False
            old_status = self._tasks[task_id]["status"]
            self._tasks[task_id]["status"] = status
            self._tasks[task_id]["updated_at"] = datetime.now(timezone.utc)
            self._add_audit(task_id, "status_changed", {"old": old_status, "new": status})
            return True

    def get_task_sla(self, task_id: str) -> Optional[dict[str, Any]]:
        """Get SLA information for a task."""
        with self._lock:
            if task_id not in self._tasks:
                return None
            task = self._tasks[task_id]
            now = datetime.now(timezone.utc)
            deadline = task["deadline"]
            return {
                "task_id": task_id,
                "task_type": task["task_type"],
                "deadline": deadline.isoformat(),
                "status": task["status"],
                "is_breached": now > deadline,
                "remaining_minutes": max(0, (deadline - now).total_seconds() / 60) if now <= deadline else 0,
                "total_minutes": (deadline - task["created_at"]).total_seconds() / 60,
            }

    def check_for_breaches(self) -> list[dict[str, Any]]:
        """Check all tasks for SLA breaches."""
        with self._lock:
            now = datetime.now(timezone.utc)
            breaches = []
            for task_id, task in self._tasks.items():
                if now > task["deadline"] and task["status"] not in ["completed", "cancelled"]:
                    breach_info = self.get_task_sla(task_id)
                    breaches.append(breach_info)
                    self._add_audit(task_id, "sla_breached", {"deadline": task["deadline"].isoformat()})
            return breaches

    def get_all_slas(self) -> list[dict[str, Any]]:
        """Get SLA info for all tracked tasks."""
        with self._lock:
            return [self.get_task_sla(tid) for tid in self._tasks.keys()]

    def _add_audit(self, task_id: str, action: str, details: dict[str, Any]) -> None:
        """Add an entry to the audit log."""
        entry = AuditEntry(
            timestamp=datetime.now(timezone.utc),
            task_id=task_id,
            action=action,
            details=details,
        )
        self._audit_log.append(entry)

    def get_audit_log(self, task_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        """Get audit log entries, optionally filtered by task_id."""
        with self._lock:
            entries = self._audit_log
            if task_id:
                entries = [e for e in entries if e.task_id == task_id]
            return [e.to_dict() for e in entries[-limit:]]


# ============================================================================
# Task State Monitor (from STEP 1)
# ============================================================================

class TaskStateMonitor:
    """Monitors task state events and tracks failure patterns."""

    def __init__(
        self,
        stuck_threshold_hours: int = 12,
        repeated_failure_window_hours: int = 6,
        repeated_failure_threshold: int = 3,
    ) -> None:
        self.stuck_threshold_hours = stuck_threshold_hours
        self.repeated_failure_window_hours = repeated_failure_window_hours
        self.repeated_failure_threshold = repeated_failure_threshold

        self._tasks: dict[str, dict[str, Any]] = {}
        self._suggested_actions: dict[str, ReworkAction] = {}
        self._lock = threading.RLock()
        self._router = create_router({
            "stuck_threshold_hours": stuck_threshold_hours,
            "max_rework_attempts": 3,
        })
        self.sla_tracker = SLATracker()

    def ingest_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """
        Ingest a task state event.

        Expected event format:
        {
            "task_id": "unique_id",
            "state": "queued|running|failed|completed",
            "task_type": "optional task type",
            "current_tool": "optional tool name",
            "error_category": "optional failure category",
            "exit_code": "optional exit code",
            "trace_hash": "optional trace hash",
            "verifier_flags": ["optional list of flags"],
            "agent_id": "optional agent identifier",
            "sla_deadline_minutes": "optional SLA deadline in minutes from now"
        }
        """
        with self._lock:
            task_id = event["task_id"]
            state_str = event["state"]
            now = datetime.now(timezone.utc)

            # Get or create task
            if task_id not in self._tasks:
                self._tasks[task_id] = {
                    "task_id": task_id,
                    "state": state_str,
                    "state_history": [],
                    "first_seen": now,
                    "failure_count": 0,
                    "recent_failures": deque(maxlen=10),
                }

            task = self._tasks[task_id]

            # Record state transition
            old_state = task.get("state")
            if old_state != state_str:
                task["state_history"].append({
                    "from": old_state,
                    "to": state_str,
                    "timestamp": now.isoformat(),
                })
                task["state"] = state_str

            # Update last heartbeat for running tasks
            if state_str == "running":
                task["last_heartbeat"] = now

            # Update task info from event
            if "task_type" in event:
                task["task_type"] = event["task_type"]
            if "current_tool" in event:
                task["current_tool"] = event["current_tool"]
            if "capabilities_required" in event:
                task["capabilities_required"] = event["capabilities_required"]

            # Process failure events
            if state_str == "failed":
                task["failure_count"] += 1

                # Determine failure category
                category = FailureCategory.UNKNOWN
                error_code = "UNKNOWN"
                if "error_category" in event:
                    try:
                        category = FailureCategory(event["error_category"])
                    except ValueError:
                        category = FailureCategory.UNKNOWN
                        error_code = event.get("error_category", "UNKNOWN")

                # Create failure signal
                failure_signal = FailureSignal(
                    error_code=event.get("error_code", error_code),
                    exit_code=event.get("exit_code"),
                    category=category,
                    trace_hash=event.get("trace_hash"),
                    message=event.get("message", ""),
                    metadata={k: v for k, v in event.items() if k.startswith("_")},
                )

                # Store failure signal
                if "failure_signals" not in task:
                    task["failure_signals"] = []
                task["failure_signals"].append(failure_signal)

                # Record in deque for repeated failure detection
                task["recent_failures"].append(now)

                # Set latest heartbeat if not set
                if "last_heartbeat" not in task:
                    task["last_heartbeat"] = now

                # Generate rework suggestion
                suggestion = self._generate_suggestion(task, state_str, failure_signal)
                if suggestion:
                    self._suggested_actions[task_id] = suggestion

                # Add to SLA tracker if not exists
                if task_id not in self.sla_tracker._tasks:
                    sla_minutes = event.get("sla_deadline_minutes", 60)
                    self.sla_tracker.add_task(task_id, task.get("task_type", "unknown"), sla_minutes)
                self.sla_tracker.update_task_status(task_id, "failed")

            # Handle completion
            elif state_str == "completed":
                if task_id in self._suggested_actions:
                    del self._suggested_actions[task_id]
                if task_id in self.sla_tracker._tasks:
                    self.sla_tracker.update_task_status(task_id, "completed")

            return {
                "task_id": task_id,
                "state": state_str,
                "status": "ingested",
                "suggestion": self._suggested_actions[task_id].to_dict() if task_id in self._suggested_actions else None,
            }

    def _generate_suggestion(self, task: dict[str, Any], state: str, failure: FailureSignal) -> Optional[ReworkAction]:
        """Generate a rework suggestion for a failed task."""
        task_info = TaskInfo(
            task_id=task["task_id"],
            state=TaskState(state),
            task_type=task.get("task_type", ""),
            current_tool=task.get("current_tool"),
            last_heartbeat=task.get("last_heartbeat"),
            failure_signals=task.get("failure_signals", []),
            rework_attempts=task.get("rework_attempts", 0),
            capabilities_required=task.get("capabilities_required", []),
            stuck_threshold_hours=self.stuck_threshold_hours,
        )
        return self._router.suggest(task_info)

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        """Get detailed task information."""
        with self._lock:
            if task_id not in self._tasks:
                return None
            task = self._tasks[task_id].copy()
            if task_id in self._suggested_actions:
                task["suggestion"] = self._suggested_actions[task_id].to_dict()
            if task_id in self.sla_tracker._tasks:
                task["sla"] = self.sla_tracker.get_task_sla(task_id)
            return task

    def get_all_tasks(self) -> list[dict[str, Any]]:
        """Get all tasks."""
        with self._lock:
            return [self.get_task(tid) for tid in self._tasks.keys()]

    def get_failing_tasks(self) -> dict[str, Any]:
        """Get tasks that are currently failing or stuck."""
        with self._lock:
            now = datetime.now(timezone.utc)
            failing = []
            for task_id, task in self._tasks.items():
                state = task["state"]
                if state in ["failed", "stuck"]:
                    failing.append(self.get_task(task_id))
                elif state == "running":
                    last_heartbeat = task.get("last_heartbeat")
                    if last_heartbeat:
                        threshold = timedelta(hours=self.stuck_threshold_hours)
                        if now - last_heartbeat > threshold:
                            task_copy = self.get_task(task_id)
                            if task_copy:
                                failing.append(task_copy)
            return {
                "count": len(failing),
                "failing_tasks": failing,
                "timestamp": now.isoformat(),
            }

    def get_suggestions(self) -> dict[str, Any]:
        """Get all current rework suggestions."""
        with self._lock:
            suggestions = []
            for task_id, action in self._suggested_actions.items():
                suggestions.append({
                    "task_id": task_id,
                    "route": action.route.value,
                    "reason": action.reason,
                    "priority": action.priority,
                    "requires_human": action.requires_human,
                    "suggested_params": action.suggested_params,
                })
            return {
                "count": len(suggestions),
                "suggestions": sorted(suggestions, key=lambda s: s["priority"]),
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }

    def get_stats(self) -> dict[str, Any]:
        """Get statistics about tracked tasks."""
        with self._lock:
            now = datetime.now(timezone.utc)
            tasks_by_state = defaultdict(int)
            stuck_count = 0
            threshold = timedelta(hours=self.stuck_threshold_hours)

            for task in self._tasks.values():
                state = task["state"]
                tasks_by_state[state] += 1
                if state == "running" and task.get("last_heartbeat"):
                    if now - task["last_heartbeat"] > threshold:
                        stuck_count += 1

            sla_breaches = len(self.sla_tracker.check_for_breaches())

            return {
                "total_tasks": len(self._tasks),
                "tasks_by_state": dict(tasks_by_state),
                "stuck_tasks": stuck_count,
                "failing_tasks": len([t for t in self._tasks.values() if t["state"] in ["failed", "stuck"]]),
                "sla_breaches": sla_breaches,
                "suggestions_pending": len(self._suggested_actions),
                "timestamp": now.isoformat(),
            }

    def get_audit_log(self, limit: int = 100) -> list[dict[str, Any]]:
        """Get audit log entries."""
        return self.sla_tracker.get_audit_log(limit=limit)


# ============================================================================
# REST API Server
# ============================================================================

class ReworkRouterHandler(BaseHTTPRequestHandler):
    """HTTP request handler for the rework router API."""
    monitor: Optional[TaskStateMonitor] = None
    server_start_time: datetime = datetime.now(timezone.utc)

    def _set_headers(self, status: int = 200, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

    def _read_json(self) -> Optional[dict[str, Any]]:
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length == 0:
            return None
        body = self.rfile.read(content_length)
        try:
            return json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            return None

    def _write_json(self, data: Any, status: int = 200) -> None:
        self._set_headers(status)
        self.wfile.write(json.dumps(data, indent=2).encode("utf-8"))

    def do_GET(self) -> None:
        if self.path == "/health":
            self._write_json({
                "status": "healthy",
                "server_start_time": self.server_start_time.isoformat(),
                "uptime_seconds": (datetime.now(timezone.utc) - self.server_start_time).total_seconds(),
            })
        elif self.path == "/stats":
            stats = self.monitor.get_stats()
            self._write_json(stats)
        elif self.path.startswith("/tasks/"):
            task_id = self.path.split("/")[-1]
            if task_id == "failing":
                result = self.monitor.get_failing_tasks()
            else:
                result = self.monitor.get_task(task_id)
                if result is None:
                    self._write_json({"error": f"Task not found: {task_id}"}, 404)
                    return
            self._write_json(result)
        elif self.path == "/suggestions":
            result = self.monitor.get_suggestions()
            self._write_json(result)
        elif self.path == "/audit":
            limit = int(self.path.split("?limit=")[-1]) if "?limit=" in self.path else 100
            result = self.monitor.get_audit_log(limit=limit)
            self._write_json({"audit_log": result})
        else:
            self._write_json({"error": "Not found"}, 404)

    def do_POST(self) -> None:
        if self.path != "/event":
            self._write_json({"error": "Not found"}, 404)
            return

        event = self._read_json()
        if event is None:
            self._write_json({"error": "Invalid JSON body"}, 400)
            return

        if "task_id" not in event or "state" not in event:
            self._write_json({"error": "Missing required fields: task_id, state"}, 400)
            return

        try:
            result = self.monitor.ingest_event(event)
            self._write_json(result)
        except ValueError as e:
            self._write_json({"error": str(e)}, 400)
        except Exception as e:
            self._write_json({"error": f"Server error: {str(e)}"}, 500)

    def log_message(self, format_str: str, *args: Any) -> None:
        """Suppress default logging."""
        pass


def run_server(host: str = "localhost", port: int = 8080) -> None:
    """Run the REST API server."""
    if not TaskStateMonitor.monitor:
        raise RuntimeError("Monitor not initialized. Create monitor first.")

    server = HTTPServer((host, port), ReworkRouterHandler)
    ReworkRouterHandler.server_start_time = datetime.now(timezone.utc)

    print(f"Starting Agent Task Rework Router API server on http://{host}:{port}")
    print("Endpoints:")
    print("  GET  /health              - Health check")
    print("  GET  /stats               - Statistics")
    print("  GET  /tasks/failing       - List failing/stuck tasks")
    print("  GET  /tasks/<task_id>     - Get task details")
    print("  GET  /suggestions         - List rework suggestions")
    print("  GET  /audit               - Audit log")
    print("  POST /event               - Ingest task state event")
    print("\nPress Ctrl+C to stop")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


# ============================================================================
# CLI Commands
# ============================================================================

def cmd_suggest(args: argparse.Namespace) -> int:
    """Handle suggest command - get rework suggestion for a task."""
    failure_signals = []
    if args.failure_category:
        fs = FailureSignal(
            error_code=args.failure_code or "unknown",
            category=FailureCategory(args.failure_category),
            trace_hash=args.trace_hash,
        )
        failure_signals.append(fs)

    task = TaskInfo(
        task_id=args.task_id,
        state=TaskState(args.state),
        task_type=args.task_type or "",
        current_tool=args.current_tool,
        failure_signals=failure_signals,
        rework_attempts=args.rework_attempts,
        stuck_threshold_hours=args.stuck_threshold or 12,
    )

    router = create_router({"stuck_threshold_hours": args.stuck_threshold or 12})
    action = router.suggest(task)

    result = {
        "task_id": args.task_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "suggestion": action.to_dict(),
    }

    if args.output:
        with open(args.output, "w") as f:
            json.dump(result, f, indent=2)
        print(f"Saved suggestion to {args.output}")
    else:
        print(json.dumps(result, indent=2))

    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Handle check command - determine if task is stuck."""
    try:
        last_heartbeat = datetime.fromisoformat(args.last_heartbeat.replace("Z", "+00:00"))
    except ValueError:
        print(f"Error: Invalid timestamp: {args.last_heartbeat}", file=sys.stderr)
        return 1

    task = TaskInfo(
        task_id=args.task_id,
        state=TaskState.RUNNING,
        last_heartbeat=last_heartbeat,
        stuck_threshold_hours=args.stuck_threshold,
    )

    is_stuck = task.is_stuck
    result = {
        "task_id": args.task_id,
        "is_stuck": is_stuck,
        "last_heartbeat": args.last_heartbeat,
        "stuck_threshold_hours": args.stuck_threshold,
    }

    print(json.dumps(result, indent=2))
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    """Handle process command - load task from JSON file."""
    task_path = Path(args.task)
    if not task_path.exists():
        print(f"Error: Task file not found: {args.task}", file=sys.stderr)
        return 1

    try:
        with task_path.open() as f:
            task_data = json.load(f)
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON: {e}", file=sys.stderr)
        return 1

    router_config = {}
    if args.stuck_threshold:
        router_config["stuck_threshold_hours"] = args.stuck_threshold
    router = create_router(router_config)

    try:
        task = load_task_from_dict(task_data)
    except KeyError as e:
        print(f"Error: Missing required field: {e}", file=sys.stderr)
        return 1

    action = router.suggest(task)

    result = {
        "task_id": task.task_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task_summary": {
            "state": task.state.value,
            "task_type": task.task_type,
            "current_tool": task.current_tool,
            "rework_attempts": task.rework_attempts,
        },
        "suggestion": action.to_dict(),
    }

    if args.output:
        with open(args.output, "w") as f:
            json.dump(result, f, indent=2)
        print(f"Saved to {args.output}")
    else:
        print(json.dumps(result, indent=2))

    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Run demonstration of the rework router with sample scenarios."""
    print("=" * 60)
    print("AGENT TASK REWORK ROUTER - DEMO")
    print("=" * 60)

    monitor = TaskStateMonitor(stuck_threshold_hours=1)

    scenarios = [
        {
            "name": "Stuck task using slow tool",
            "task": TaskInfo(
                task_id="stuck_001",
                state=TaskState.RUNNING,
                task_type="search",
                current_tool="web_search",
                last_heartbeat=datetime.now(timezone.utc) - timedelta(hours=2),
                stuck_threshold_hours=1,
            ),
        },
        {
            "name": "Failed task - timeout",
            "task": TaskInfo(
                task_id="fail_001",
                state=TaskState.FAILED,
                task_type="data_fetch",
                current_tool="web_search",
                failure_signals=[
                    FailureSignal(
                        error_code="TIMEOUT_500",
                        category=FailureCategory.TIMEOUT,
                    )
                ],
            ),
        },
        {
            "name": "Failed task - integration gap",
            "task": TaskInfo(
                task_id="fail_002",
                state=TaskState.FAILED,
                task_type="api_call",
                current_tool="database_query",
                failure_signals=[
                    FailureSignal(
                        error_code="CONNECTION_ERROR",
                        category=FailureCategory.INTEGRATION_GAP,
                    )
                ],
            ),
        },
        {
            "name": "Failed task - logic drift",
            "task": TaskInfo(
                task_id="fail_003",
                state=TaskState.FAILED,
                task_type="code_gen",
                failure_signals=[
                    FailureSignal(
                        error_code="OUTPUT_MISMATCH",
                        trace_hash="abc123",
                        category=FailureCategory.LOGIC_DRIFT,
                    )
                ],
            ),
        },
        {
            "name": "Failed task - unknown error (escalate)",
            "task": TaskInfo(
                task_id="fail_004",
                state=TaskState.FAILED,
                task_type="misc",
                failure_signals=[
                    FailureSignal(
                        error_code="MISC_ERROR",
                        category=FailureCategory.UNKNOWN,
                    )
                ],
            ),
        },
        {
            "name": "Queued task - no action",
            "task": TaskInfo(
                task_id="queued_001",
                state=TaskState.QUEUED,
                task_type="analysis",
            ),
        },
        {
            "name": "Max rework attempts exceeded",
            "task": TaskInfo(
                task_id="exhausted_001",
                state=TaskState.FAILED,
                task_type="process",
                rework_attempts=5,
                failure_signals=[
                    FailureSignal(error_code="ERROR", category=FailureCategory.NETWORK)
                ],
            ),
        },
    ]

    for scenario in scenarios:
        print(f"\nScenario: {scenario['name']}")
        print("-" * 40)
        task = scenario["task"]
        print(f"  Task ID: {task.task_id}")
        print(f"  State: {task.state.value}")
        print(f"  Current tool: {task.current_tool or 'N/A'}")
        print(f"  Failure signals: {len(task.failure_signals)}")

        router = create_router()
        action = router.suggest(task)
        print(f"\n  SUGGESTION:")
        print(f"    Route: {action.route.value}")
        print(f"    Reason: {action.reason}")
        if action.suggested_params:
            print(f"    Params: {action.suggested_params}")
        print(f"    Priority: {action.priority}")
        print(f"    Requires human: {action.requires_human}")

    print("\n" + "=" * 60)
    print("Demo complete. Use --output or task JSON files for automation.")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    """Start the REST API server."""
    global monitor_instance
    monitor_instance = TaskStateMonitor(
        stuck_threshold_hours=args.stuck_threshold or 12,
        repeated_failure_threshold=args.repeated_threshold or 3,
    )
    ReworkRouterHandler.monitor = monitor_instance
    run_server(host=args.host, port=args.port)
    return 0


def cmd_test_api(args: argparse.Namespace) -> int:
    """Run API integration tests."""
    import subprocess
    result = subprocess.run(
        [sys.executable, "test_api.py"],
        capture_output=False,
    )
    return result.returncode


# ============================================================================
# Main CLI
# ============================================================================

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Agent Task Rework Router with SLA Escalation - route stuck/failing tasks intelligently",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Get suggestion for a failed task
  python3 main.py suggest --task-id task_123 --state failed \\
      --failure-category timeout --task-type search

  # Check if a task is stuck
  python3 main.py check --task-id task_456 --state running \\
      --last-heartbeat "2025-01-15T10:00:00Z"

  # Process a full task JSON definition
  python3 main.py process --task task.json --output suggestion.json

  # Run demo with sample scenarios
  python3 main.py demo

  # Start REST API server
  python3 main.py serve --port 8080

  # Run API integration tests
  python3 main.py test-api
        """,
    )

    subparsers = parser.add_subparsers(dest="command", help="Command to execute")

    # Suggest command
    suggest_parser = subparsers.add_parser("suggest", help="Get rework suggestion for a task")
    suggest_parser.add_argument("--task-id", required=True, help="Unique task identifier")
    suggest_parser.add_argument("--state", required=True,
                               choices=["queued", "running", "failed", "stuck", "completed"],
                               help="Current task state")
    suggest_parser.add_argument("--task-type", help="Type of task (e.g., search, code, analysis)")
    suggest_parser.add_argument("--current-tool", help="Currently assigned tool")
    suggest_parser.add_argument("--failure-category",
                               choices=[c.value for c in FailureCategory],
                               help="Failure category if state is failed")
    suggest_parser.add_argument("--failure-code", help="Error code from failure")
    suggest_parser.add_argument("--trace-hash", help="Trace hash for drift detection")
    suggest_parser.add_argument("--rework-attempts", type=int, default=0,
                               help="Number of previous rework attempts")
    suggest_parser.add_argument("--stuck-threshold", type=int,
                               help="Hours before task considered stuck (default: 12)")
    suggest_parser.add_argument("--output", "-o", help="Output suggestion to JSON file")

    # Check command
    check_parser = subparsers.add_parser("check", help="Check if task is stuck")
    check_parser.add_argument("--task-id", required=True, help="Unique task identifier")
    check_parser.add_argument("--state", required=True, help="Current task state")
    check_parser.add_argument("--last-heartbeat", required=True,
                             help="ISO timestamp of last heartbeat")
    check_parser.add_argument("--stuck-threshold", type=int, default=12,
                             help="Hours before considered stuck (default: 12)")

    # Process command
    process_parser = subparsers.add_parser("process", help="Process task from JSON file")
    process_parser.add_argument("--task", required=True, help="Path to task JSON file")
    process_parser.add_argument("--output", "-o", help="Output path for suggestion")
    process_parser.add_argument("--stuck-threshold", type=int,
                               help="Hours before task considered stuck")

    # Demo command
    demo_parser = subparsers.add_parser("demo", help="Run demonstration with sample scenarios")

    # Serve command
    serve_parser = subparsers.add_parser("serve", help="Start REST API server")
    serve_parser.add_argument("--host", default="localhost", help="Host to bind (default: localhost)")
    serve_parser.add_argument("--port", type=int, default=8080, help="Port to bind (default: 8080)")
    serve_parser.add_argument("--stuck-threshold", type=int,
                             help="Hours before task considered stuck (default: 12)")
    serve_parser.add_argument("--repeated-threshold", type=int,
                             help="Failure count threshold for escalation (default: 3)")

    # Test-api command
    test_parser = subparsers.add_parser("test-api", help="Run API integration tests")

    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 1

    handlers = {
        "suggest": cmd_suggest,
        "check": cmd_check,
        "process": cmd_process,
        "demo": cmd_demo,
        "serve": cmd_serve,
        "test-api": cmd_test_api,
    }

    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())

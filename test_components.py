#!/usr/bin/env python3
"""Unit tests for Agent Task Rework Router — Core Implementation (STEP 3)."""

import sys
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

from main import (
    ReworkRouter,
    TaskInfo,
    TaskState,
    FailureCategory,
    FailureSignal,
    ReworkAction,
    ReworkRoute,
    create_router,
    load_task_from_dict,
)


def test_task_info():
    """Test TaskInfo data class."""
    print("Testing TaskInfo...")

    # Basic task
    task = TaskInfo(
        task_id="test_001",
        state=TaskState.RUNNING,
        task_type="search"
    )
    assert task.task_id == "test_001"
    assert task.state == TaskState.RUNNING
    assert task.rework_attempts == 0
    print("  ✓ Basic TaskInfo creation")

    # Stickiness detection
    task = TaskInfo(
        task_id="stuck_test",
        state=TaskState.RUNNING,
        task_type="search",
        last_heartbeat=datetime.now(timezone.utc) - timedelta(hours=13),
        stuck_threshold_hours=12
    )
    assert task.is_stuck is True
    print("  ✓ Stuck detection works")

    # Not stuck
    task = TaskInfo(
        task_id="not_stuck",
        state=TaskState.RUNNING,
        task_type="search",
        last_heartbeat=datetime.now(timezone.utc) - timedelta(hours=1),
        stuck_threshold_hours=12
    )
    assert task.is_stuck is False
    print("  ✓ Non-stuck detection works")

    print("✓ TaskInfo tests passed\n")
    return True


def test_router_basic():
    """Test basic router functionality."""
    print("Testing ReworkRouter basic functionality...")

    router = ReworkRouter(stuck_threshold_hours=12, max_rework_attempts=3)

    # Queued task - no action
    task = TaskInfo(task_id="q1", state=TaskState.QUEUED, task_type="search")
    action = router.suggest(task)
    assert action.route == ReworkRoute.NO_ACTION
    print("  ✓ Queued task: no action")

    # Completed task - no action
    task = TaskInfo(task_id="c1", state=TaskState.COMPLETED, task_type="search")
    action = router.suggest(task)
    assert action.route == ReworkRoute.NO_ACTION
    print("  ✓ Completed task: no action")

    print("✓ ReworkRouter basic tests passed\n")
    return True


def test_failure_routing():
    """Test failure category routing."""
    print("Testing failure category routing...")

    router = ReworkRouter()

    # Timeout -> retry_safer
    task = TaskInfo(
        task_id="f1",
        state=TaskState.FAILED,
        task_type="search",
        failure_signals=[
            FailureSignal(error_code="TIMEOUT", category=FailureCategory.TIMEOUT)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.RETRY_SAFER
    assert "timeout_multiplier" in action.suggested_params
    print("  ✓ Timeout -> retry_safer")

    # Network failure -> retry_safer
    task = TaskInfo(
        task_id="f2",
        state=TaskState.FAILED,
        task_type="search",
        failure_signals=[
            FailureSignal(error_code="NET_ERR", category=FailureCategory.NETWORK)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.RETRY_SAFER
    assert "retry_count" in action.suggested_params
    print("  ✓ Network -> retry_safer")

    # Integration gap -> run_integration_gap
    task = TaskInfo(
        task_id="f3",
        state=TaskState.FAILED,
        task_type="api_call",
        failure_signals=[
            FailureSignal(error_code="CONN_ERR", category=FailureCategory.INTEGRATION_GAP)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.RUN_INTEGRATION_GAP
    print("  ✓ Integration gap -> run_integration_gap")

    # Logic drift -> run_logic_drift
    task = TaskInfo(
        task_id="f4",
        state=TaskState.FAILED,
        task_type="code_gen",
        failure_signals=[
            FailureSignal(
                error_code="MISMATCH",
                trace_hash="abc123",
                category=FailureCategory.LOGIC_DRIFT
            )
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.RUN_LOGIC_DRIFT
    assert action.suggested_params.get("baseline_trace") == "abc123"
    print("  ✓ Logic drift -> run_logic_drift")

    # Prompt drift -> run_prompt_drift
    task = TaskInfo(
        task_id="f5",
        state=TaskState.FAILED,
        task_type="text_gen",
        failure_signals=[
            FailureSignal(error_code="PROMPT_DRIFT", category=FailureCategory.PROMPT_DRIFT)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.RUN_PROMPT_DRIFT
    print("  ✓ Prompt drift -> run_prompt_drift")

    # Auth failure -> escalate
    task = TaskInfo(
        task_id="f6",
        state=TaskState.FAILED,
        task_type="api_call",
        failure_signals=[
            FailureSignal(error_code="AUTH_ERR", category=FailureCategory.AUTH)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.ESCALATE_HUMAN
    assert action.requires_human is True
    print("  ✓ Auth -> escalate_human")

    # Unknown -> escalate
    task = TaskInfo(
        task_id="f7",
        state=TaskState.FAILED,
        task_type="misc",
        failure_signals=[
            FailureSignal(error_code="UNKNOWN", category=FailureCategory.UNKNOWN)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.ESCALATE_HUMAN
    print("  ✓ Unknown -> escalate_human")

    print("✓ Failure routing tests passed\n")
    return True


def test_stuck_routing():
    """Test stuck task routing."""
    print("Testing stuck task routing...")

    router = ReworkRouter()

    # Stuck task with slow tool -> retry_safer
    task = TaskInfo(
        task_id="stuck1",
        state=TaskState.RUNNING,
        task_type="search",
        current_tool="web_search",
        last_heartbeat=datetime.now(timezone.utc) - timedelta(hours=2),
        stuck_threshold_hours=1
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.RETRY_SAFER
    assert "timeout_multiplier" in action.suggested_params
    print("  ✓ Stuck with slow tool -> retry_safer")

    # Stuck task without slow tool -> escalate
    task = TaskInfo(
        task_id="stuck2",
        state=TaskState.RUNNING,
        task_type="custom",
        current_tool="custom_tool",
        last_heartbeat=datetime.now(timezone.utc) - timedelta(hours=2),
        stuck_threshold_hours=1
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.ESCALATE_HUMAN
    print("  ✓ Stuck unknown -> escalate_human")

    print("✓ Stuck routing tests passed\n")
    return True


def test_max_rework_attempts():
    """Test max rework attempts limit."""
    print("Testing max rework attempts...")

    router = ReworkRouter(max_rework_attempts=3)

    task = TaskInfo(
        task_id="exhausted",
        state=TaskState.FAILED,
        task_type="search",
        rework_attempts=3,  # At limit
        failure_signals=[
            FailureSignal(error_code="TIMEOUT", category=FailureCategory.TIMEOUT)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.ESCALATE_HUMAN
    assert "Maximum rework attempts" in action.reason
    print("  ✓ At limit -> escalate")

    # Below limit should work normally
    task = TaskInfo(
        task_id="ok",
        state=TaskState.FAILED,
        task_type="search",
        rework_attempts=2,
        failure_signals=[
            FailureSignal(error_code="TIMEOUT", category=FailureCategory.TIMEOUT)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.RETRY_SAFER
    print("  ✓ Below limit -> normal routing")

    print("✓ Max rework attempts tests passed\n")
    return True


def test_tool_swap():
    """Test tool swap fallback."""
    print("Testing tool swap fallback...")

    router = ReworkRouter()

    # Unknown failure category but tool can be swapped
    task = TaskInfo(
        task_id="swap_test",
        state=TaskState.FAILED,
        task_type="search",
        current_tool="web_search",
        capabilities_required=["lookup", "retrieve", "web"],
        failure_signals=[
            FailureSignal(error_code="MYSTERY", category=FailureCategory.UNKNOWN)
        ]
    )
    action = router.suggest(task)
    assert action.route == ReworkRoute.SWAP_TOOL, f"Expected SWAP_TOOL, got {action.route}"
    assert "new_tool" in action.suggested_params
    print("  ✓ Unknown category -> tool swap")

    print("✓ Tool swap tests passed\n")
    return True


def test_json_serialization():
    """Test JSON serialization of actions."""
    print("Testing JSON serialization...")

    action = ReworkAction(
        route=ReworkRoute.RETRY_SAFER,
        reason="Test reason",
        suggested_params={"timeout": 30},
        priority=2,
        eta_seconds=300,
        requires_human=False
    )

    d = action.to_dict()
    assert d["route"] == "retry_safer"
    assert d["reason"] == "Test reason"
    assert d["suggested_params"]["timeout"] == 30
    assert d["priority"] == 2
    assert d["eta_seconds"] == 300
    assert d["requires_human"] is False
    print("  ✓ Action to_dict works")

    # JSON round-trip
    json_str = json.dumps(d)
    loaded = json.loads(json_str)
    assert loaded == d
    print("  ✓ JSON round-trip works")

    print("✓ JSON serialization tests passed\n")
    return True


def test_create_router():
    """Test factory function."""
    print("Testing create_router factory...")

    config = {
        "stuck_threshold_hours": 6,
        "max_rework_attempts": 5
    }
    router = create_router(config)
    assert router.stuck_threshold_hours == 6
    assert router.max_rework_attempts == 5
    print("  ✓ Factory with config")

    router = create_router()
    assert router.stuck_threshold_hours == 12
    assert router.max_rework_attempts == 3
    print("  ✓ Factory with defaults")

    print("✓ Factory tests passed\n")
    return True


def test_load_task_from_json():
    """Test JSON deserialization."""
    print("Testing load_task_from_json...")

    data = {
        "task_id": "json_test_001",
        "state": "failed",
        "task_type": "data_fetch",
        "current_tool": "web_search",
        "last_heartbeat": "2025-01-15T10:00:00Z",
        "rework_attempts": 1,
        "capabilities_required": ["search", "retrieve"],
        "failure_signals": [
            {
                "error_code": "TIMEOUT_500",
                "exit_code": 1,
                "category": "timeout",
                "trace_hash": "abc123"
            }
        ]
    }

    task = load_task_from_dict(data)
    assert task.task_id == "json_test_001"
    assert task.state == TaskState.FAILED
    assert task.task_type == "data_fetch"
    assert task.current_tool == "web_search"
    assert task.rework_attempts == 1
    assert len(task.failure_signals) == 1
    assert task.failure_signals[0].category == FailureCategory.TIMEOUT
    print("  ✓ JSON deserialization works")

    print("✓ JSON loader tests passed\n")
    return True


def main():
    """Run all tests."""
    print("=" * 60)
    print("Agent Task Rework Router - Core Component Tests (STEP 3)")
    print("=" * 60 + "\n")

    all_passed = True
    tests = [
        test_task_info,
        test_router_basic,
        test_failure_routing,
        test_stuck_routing,
        test_max_rework_attempts,
        test_tool_swap,
        test_json_serialization,
        test_create_router,
        test_load_task_from_json,
    ]

    for test in tests:
        try:
            test()
        except AssertionError as e:
            print(f"✗ {test.__name__} failed: {e}")
            import traceback
            traceback.print_exc()
            all_passed = False
        except Exception as e:
            print(f"✗ {test.__name__} error: {e}")
            import traceback
            traceback.print_exc()
            all_passed = False

    if all_passed:
        print("=" * 60)
        print("ALL TESTS PASSED!")
        print("=" * 60)
        return 0
    else:
        print("=" * 60)
        print("SOME TESTS FAILED")
        print("=" * 60)
        return 1


if __name__ == "__main__":
    sys.exit(main())

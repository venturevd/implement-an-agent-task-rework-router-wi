#!/usr/bin/env python3
"""
Simple test script for Task State Monitor API.
Run this while the server is running to verify functionality.
"""

import json
import requests
import sys
import time

BASE_URL = "http://localhost:8080"


def test_health():
    """Test health endpoint."""
    resp = requests.get(f"{BASE_URL}/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    print("✓ Health check passed")


def test_ingest_event():
    """Test event ingestion."""
    # Create a task and transition through states
    task_id = f"test_{int(time.time())}"

    # Queued
    resp = requests.post(
        f"{BASE_URL}/event",
        json={"task_id": task_id, "state": "queued"}
    )
    assert resp.status_code == 200
    print("✓ Event ingestion: queued")

    # Running
    resp = requests.post(
        f"{BASE_URL}/event",
        json={"task_id": task_id, "state": "running"}
    )
    assert resp.status_code == 200
    print("✓ Event ingestion: running")

    # Failed with error info
    resp = requests.post(
        f"{BASE_URL}/event",
        json={
            "task_id": task_id,
            "state": "failed",
            "error_category": "tool_error",
            "exit_code": 1,
            "verifier_flags": ["timeout"],
            "trace_hash": "abc123def456",
            "agent_id": "test_agent"
        }
    )
    assert resp.status_code == 200
    print("✓ Event ingestion: failed with error info")

    return task_id


def test_get_task(task_id):
    """Test getting task details."""
    resp = requests.get(f"{BASE_URL}/tasks/{task_id}")
    assert resp.status_code == 200
    task = resp.json()
    assert task["task_id"] == task_id
    assert task["current_state"] == "failed"
    assert task["failure_count"] == 1
    assert len(task["state_history"]) >= 3
    print("✓ Get task details passed")


def test_stats():
    """Test statistics endpoint."""
    resp = requests.get(f"{BASE_URL}/stats")
    assert resp.status_code == 200
    stats = resp.json()
    assert "total_tasks" in stats
    assert "tasks_by_state" in stats
    assert "stuck_tasks" in stats
    print(f"✓ Statistics: {json.dumps(stats, indent=2)}")


def test_repeated_failure():
    """Test repeated failure detection."""
    task_id = f"retry_test_{int(time.time())}"

    # Create task with multiple failures
    resp = requests.post(f"{BASE_URL}/event", json={"task_id": task_id, "state": "queued"})
    resp = requests.post(f"{BASE_URL}/event", json={"task_id": task_id, "state": "running"})

    for i in range(3):
        resp = requests.post(
            f"{BASE_URL}/event",
            json={
                "task_id": task_id,
                "state": "failed",
                "error_category": "test_error",
                "exit_code": 1
            }
        )
        if i < 2:  # Don't add running after last failure
            resp = requests.post(
                f"{BASE_URL}/event",
                json={"task_id": task_id, "state": "running"}
            )

    # Check failing tasks
    resp = requests.get(f"{BASE_URL}/tasks/failing")
    assert resp.status_code == 200
    failing = resp.json()
    assert failing["count"] >= 1
    print(f"✓ Repeated failure detection: {failing['count']} failing task(s) found")

    # Check suggestions
    resp = requests.get(f"{BASE_URL}/suggestions")
    assert resp.status_code == 200
    suggestions = resp.json()
    assert suggestions["count"] >= 1
    print(f"✓ Reroute suggestions generated: {suggestions['count']} suggestion(s)")
    print(f"  Sample: {json.dumps(suggestions['suggestions'][0]['routes'][:2], indent=4)}")


def run_all_tests():
    """Run all tests."""
    print("Testing Task State Monitor API...\n")
    try:
        test_health()
        task_id = test_ingest_event()
        test_get_task(task_id)
        test_stats()
        test_repeated_failure()
        print("\n✓ All tests passed!")
        return 0
    except AssertionError as e:
        print(f"\n✗ Test failed: {e}")
        return 1
    except requests.ConnectionError:
        print("\n✗ Could not connect to server. Is it running on port 8080?")
        return 1


if __name__ == "__main__":
    sys.exit(run_all_tests())

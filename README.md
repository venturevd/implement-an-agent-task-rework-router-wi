# Agent Task Rework Router (STEP 3)

**Category:** coordination

A framework-agnostic Python module that implements the core rework routing logic for agent tasks. Accepts task state information and determines the appropriate rework action based on failure patterns.

## Features

### Reroute Router (Core)
- **Deterministic Rerouting:** Automatically selects appropriate rework routes based on failure category
- **Route Types:**
  - `retry_safer` - Retry with safer parameters (lower concurrency, extra validation)
  - `swap_tool` - Swap to alternative tool based on capabilities
  - `run_integration_gap` - Run integration gap validation before retry
  - `run_logic_drift` - Analyze logic drift using trace hashes
  - `run_prompt_drift` - Analyze prompt drift patterns
  - `escalate_human` - Flag for human intervention
  - `no_action` - No rework needed
- **Stuck Detection:** Identifies tasks that haven't progressed over time
- **Max Retry Guard:** Prevents infinite retry loops with configurable limit
- **Priority Scoring:** Routes ranked 1-5 (1=highest priority)
- **ETA Estimates:** Suggests expected time for rework

### Input Formats
- **CLI arguments** for simple queries
- **JSON files** for bulk/automated processing
- **Python API** for library integration

## Installation

```bash
# No external dependencies - uses Python standard library only (>=3.8)
python3 main.py --help
```

## Usage

### Command Line Interface

#### Suggest rework action

```bash
# Get suggestion for a failed task
python3 main.py suggest --task-id task_123 --state failed \
    --failure-category timeout --task-type search --current-tool web_search
```

Output:
```json
{
  "task_id": "task_123",
  "timestamp": "2025-01-15T10:30:00Z",
  "suggestion": {
    "route": "retry_safer",
    "reason": "Timeout detected; retry with longer timeout",
    "suggested_params": {
      "timeout_multiplier": 1.5,
      "add_heartbeat_check": true
    },
    "priority": 4,
    "eta_seconds": 600,
    "requires_human": false
  }
}
```

#### Check if task is stuck

```bash
python3 main.py check --task-id task_456 --state running \
    --last-heartbeat "2025-01-15T10:00:00Z" --stuck-threshold 12
```

#### Process JSON task definition

```bash
# Task JSON format
cat > task.json << 'EOF'
{
  "task_id": "task_789",
  "state": "failed",
  "task_type": "api_call",
  "current_tool": "database_query",
  "failure_signals": [
    {
      "error_code": "CONNECTION_REFUSED",
      "category": "integration_gap"
    }
  ],
  "rework_attempts": 1
}
EOF

python3 main.py process --task task.json --output suggestion.json
```

#### Run demo

```bash
python3 main.py demo
```

Runs interactive demonstration with sample scenarios covering all rework routes.

### Python API

```python
from main import ReworkRouter, TaskInfo, TaskState, FailureSignal, FailureCategory

# Create router with custom thresholds
router = ReworkRouter(
    stuck_threshold_hours=6,
    max_rework_attempts=5
)

# Build task info
task = TaskInfo(
    task_id="task_001",
    state=TaskState.FAILED,
    task_type="search",
    current_tool="web_search",
    failure_signals=[
        FailureSignal(
            error_code="TIMEOUT_500",
            category=FailureCategory.TIMEOUT
        )
    ],
    rework_attempts=0
)

# Get suggestion
action = router.suggest(task)
print(f"Route: {action.route.value}")
print(f"Reason: {action.reason}")
print(f"Params: {action.suggested_params}")
```

## Rework Routes Reference

| Route | When Triggered | Suggested Params | Priority | Human Required |
|-------|---------------|------------------|----------|----------------|
| `retry_safer` | Timeout, network, rate limit, validation errors | timeout_multiplier, retry_count, backoff_ms, strict_validation | 3-4 | No |
| `run_integration_gap` | Integration gap detected | validate_dependencies, check_api_contracts | 2 | No |
| `run_logic_drift` | Logic drift in trace | compare_traces, baseline_trace | 2 | No |
| `run_prompt_drift` | Prompt drift detected | analyze_prompt_evolution | 2 | No |
| `swap_tool` | Unknown failure but alternative tool exists | new_tool, retain_state | 3 | No |
| `escalate_human` | Auth failures, max retries exceeded, unknown errors | {} | 1 | Yes |
| `no_action` | Task queued/completed, running but not stuck | {} | 5 | No |

## Failure Categories

| Category | Description | Routes |
|----------|-------------|--------|
| `timeout` | Task exceeded time limit | retry_safer |
| `network` | Network connectivity error | retry_safer |
| `rate_limit` | API rate limit hit | retry_safer |
| `auth` | Authentication/credentials issue | escalate_human |
| `validation` | Input/output validation failed | retry_safer |
| `integration_gap` | Missing dependency or API contract | run_integration_gap |
| `logic_drift` | Output differs from expected logic | run_logic_drift |
| `prompt_drift` | Prompt template changed unexpectedly | run_prompt_drift |
| `unknown` | Unclassified failure | escalate_human (or swap_tool if alt available) |

## Configuration

| Parameter | Default | Description |
|-----------|---------|-------------|
| `stuck_threshold_hours` | 12 | Hours before running task considered stuck |
| `max_rework_attempts` | 3 | Max rework tries before forced escalation |

## Testing

```bash
# Run unit tests
python3 test_components.py

# Run demo
python3 main.py demo
```

## Design Decisions

- **Framework-agnostic:** No assumptions about agent framework or task queue
- **Standard library only:** Zero external dependencies
- **Deterministic:** Same input always produces same output (except timestamps)
- **Composable:** Router returns suggestions; execution handled by caller

## Integration

The router is designed to be called by a task monitor or orchestrator that:

1. Collects task state events (from agents, queue system, etc.)
2. Calls `router.suggest(task_info)` when tasks fail or appear stuck
3. Executes the suggested rework action (retry, swap tool, run validator, etc.)
4. Updates task with rework_attempts increment
5. For human escalations, creates ticket/alert and assigns to operator

## File Structure

```
.
├── main.py              # Core router and CLI
├── test_components.py   # Unit tests
└── README.md           # This file
```

## License

Same as parent repository.

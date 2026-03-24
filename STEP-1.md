# Step 1: Core: Create Task State Monitor

**File to create:** `main.py`
**Estimated size:** ~120 lines

## Instructions

Write a Python script that: Write a Python script that monitors task state events (queued/running/failed/stuck) and tracks failure signals (error category, tool exit codes, verifier flags, trace hashes). The script should:

1. Accept task state events via a queue or API
2. Track task state transitions with timestamps
3. Detect when tasks are stuck (no state change for N minutes)
4. Detect repeated failures within a time window
5. Provide a simple API to check task status and get failure statistics

Use standard Python libr

## Verification

Run: `python3 main.py --help`

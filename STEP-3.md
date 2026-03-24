# Step 3: Core: Implement Rework Router

**File to create:** `main.py`
**Estimated size:** ~120 lines

## Instructions

Write a Python script that: Write a Python script that implements the rework routing logic. This script should:

1. Accept task state information from the task monitor
2. Implement deterministic rework routes:
   - Retry with safer parameters (lower concurrency, extra validation)
   - Swap tools based on failure patterns
   - Escalate to human review for complex cases
3. Track rework attempts and their outcomes
4. Provide a simple API to get suggested rework actions

The script should be framework-agnostic and use standard

## Verification

Run: `python3 main.py --help`

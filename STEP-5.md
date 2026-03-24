# Step 5: Create SLA Tracker and Audit Logger

**File to create:** `main.py`
**Estimated size:** ~200 lines

## Instructions

Write a Python module that:
1. Tracks task SLAs with start time, deadline, and current status
2. Detects SLA breaches when deadlines are missed
3. Maintains an audit log of all task state changes
4. Provides methods to update task status and add audit entries

The module should use standard Python libraries (datetime, logging) and store data in memory (dicts/lists) for simplicity.

Example usage:
```python
from sla_tracker import SLATracker

# Initialize tracker
tracker = SLATracker()

# Add a task with 1-hour SLA
task_id = tracker.add_task('process_payment', deadline_minutes=60)

# Update task status
tracker.update_task_status(task_id, 'in_progress')
tracker.update_task_status(task_id, 'completed')

# Check for SLA breaches
tracker.check_for_breaches()

# Get audit log
audit_log = tracker.get_audit_log()
```

## Verification

Run: `python3 main.py --help`

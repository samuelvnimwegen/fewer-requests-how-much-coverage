"""Response faults: the single edits a recorded response can receive."""

from lesstests.faults import run
from lesstests.faults.plan import FaultPlan

# Existing Python callers import the plan from the live runner module.
run.FaultPlan = FaultPlan

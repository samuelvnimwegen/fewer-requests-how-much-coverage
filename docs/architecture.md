# How the code is laid out

Each folder in `src/lesstests` is one step of the tool.

| Folder | What it does | Uses |
|---|---|---|
| `traffic` | One request with its answer, the recording of a suite and the API description | nothing |
| `running` | Runs a suite behind the proxy and notes which test sent what | `traffic` |
| `items` | Decides **what counts**: the facts a test shows in its traffic | `traffic` |
| `picking` | Decides **which tests stay**, and repairs a pick that fails alone | `items`, `traffic` |
| `measuring` | Runs a recorded suite again, with planted faults when asked | `running`, `items`, `traffic` |
| `commands` | One file per command. Reads the options, calls the steps and prints | all of them |
| `hooks` | The files that go into the test runner. They import nothing from the tool | nothing |

A folder only imports from the folders in its last column, so there are no circles.

## Adding a rule

* A new idea of **what counts** is a class in `items` with `per_test()`. See `ItemReader` in `items/item.py`.
* A new way to **choose** is a class in `picking` with `pick(pool, size)`. See `Picker` in `picking/pool.py`.

`SuiteReducer` in `picking/reduction.py` makes a pick without the command line:

```python
from pathlib import Path

from lesstests.items.traffic_items import TrafficItems
from lesstests.picking.reduction import SuiteReducer
from lesstests.traffic.recording import SuiteRecording

recording = SuiteRecording.load(Path("run"))
reduction = SuiteReducer(recording, TrafficItems(recording.passed)).reduce(share=0.5)
print(reduction.kept)
```

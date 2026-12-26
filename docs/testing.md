# Running tests

Run the suite in one process with `uv run pytest -q`. To finish sooner on a machine with spare cores, run the offline tests in four processes.

```sh
LESSTESTS_LIVE=0 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 uv run pytest -q -n 4
```

The workers use more CPU and memory. Keep live tests in one process because they share service names and ports.

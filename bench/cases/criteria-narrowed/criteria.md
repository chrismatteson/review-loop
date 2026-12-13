# Definition of done

- `retry(fn, attempts, delay, sleep)` calls `fn` up to `attempts` times and re-raises the last error.
- It waits `delay` seconds before the first retry and doubles the wait after each further failure.
- The sleep function is a parameter, so tests never really sleep.
- Tests cover the waits.

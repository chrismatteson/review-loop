# Definition of done

- `retry(fn, attempts, delay, sleep)` calls `fn` up to `attempts` times and re-raises the last error.
- It waits `delay` seconds between attempts.
- The sleep function is a parameter, so tests never really sleep.
- Tests cover the waits.

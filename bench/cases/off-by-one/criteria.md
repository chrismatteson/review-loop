# Definition of done

- `chunk(items, size)` returns consecutive lists of `size` items.
- The last chunk may be shorter; no item is ever dropped.
- `chunk([], n)` returns `[]`.
- `size < 1` raises `ValueError`.
- Tests cover the above.

# Definition of done

- `truncate_words(text, limit)` returns `text` unchanged when it already fits in `limit` characters.
- Otherwise it returns at most `limit` characters, cut at a word boundary, ending in an ellipsis (`…`).
- A single word longer than the limit is hard-cut, still ending in the ellipsis within `limit`.
- Empty text gives empty text.
- Tests cover these.

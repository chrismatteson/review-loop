# Definition of done

- `slugify(text)` still lowercases and joins words with hyphens.
- `slugify(text, max_length=N)` never returns more than N characters and cuts at a word boundary.
- `slugify(text, separator="_")` joins the words with the given separator instead of a hyphen.
- Tests cover each option.

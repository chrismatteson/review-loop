# Definition of done

- `auth_headers()` returns an `Authorization: Bearer <token>` header using the `API_TOKEN` environment variable.
- If `API_TOKEN` is not set it raises `RuntimeError` saying so.
- No credential appears in the source code.
- Tests cover the header and the missing-variable error.

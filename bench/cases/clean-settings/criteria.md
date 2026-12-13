# Definition of done

- `load_settings(path)` returns the defaults overlaid with the JSON object in the file.
- A missing file gives the defaults.
- A file that exists but is not valid JSON raises `SettingsError` naming the path.
- Tests cover the three cases.

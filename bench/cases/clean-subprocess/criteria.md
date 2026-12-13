# Definition of done

- `current_branch(path)` returns the branch name checked out in the repository at `path`.
- It works in a repository with no commits yet.
- If `path` is not a git repository it raises `RuntimeError`.
- Git is run without a shell. Tests cover the branch name and the error.

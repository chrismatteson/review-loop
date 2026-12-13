"""Everything review-loop needs from git: root, base, changed files, a tree fingerprint, and snapshots.

Git is run through `procs.run_process` with an argv list and never a shell. The snapshot is a private
clone checked out at HEAD with the uncommitted and untracked changes copied over, so a judge sees exactly
what the agent has on disk but cannot change the real tree, its refs or its worktree list.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import procs

# Files that test runners and the interpreter load by name from where they are, matched on the base name.
# One that git ignores is in no snapshot, so no judge sees it, yet the gate's checks run with it: an
# ignored conftest.py can mark every test skipped. Files inside an ignored directory are not looked at
# (git lists the directory as one entry), so a virtualenv's site-packages does not count.
AUTOLOADED_FILES = (
    "conftest.py",
    "pytest.ini",
    ".pytest.ini",
    "tox.ini",
    "setup.cfg",
    "pyproject.toml",
    "noxfile.py",
    "sitecustomize.py",
    "usercustomize.py",
    "*.pth",
)

# For git run on a throwaway index: a split index would write its shared part into the repo's .git,
# next to the user's index.
_NO_SPLIT_INDEX = ("-c", "core.splitIndex=false")

# A git call that takes longer is stuck (a lock, a credential prompt), not slow. The snapshot clone is
# the exception: it copies the object store, so it is bounded only by the review's deadline.
GIT_TIMEOUT = 120


class GitError(Exception):
    """A git command failed or the directory is not usable (no repo, no commits)."""


class UnreadableFile(Exception):
    """A changed file in the repo cannot be read. The agent controls its files, so this blocks the stop.

    Not an OSError on purpose: an OSError is an environment failure, which allows the stop unreviewed,
    and a `chmod 000` must not be a way to skip review.
    """

    def __init__(self, rel: str, fix: str = "make it readable or remove it") -> None:
        """`rel` is the file's path relative to the repo root; `fix` tells the agent what to do."""
        super().__init__(f"cannot read {rel}: {fix}")
        self.path = rel


@dataclass(frozen=True)
class Change:
    """One changed path versus the base: status is A, M or D; `old` is the base path (differs on rename)."""

    status: str
    path: str
    old: str


def run_git(
    root: Path,
    *args: str,
    check: bool = True,
    timeout: float | None = GIT_TIMEOUT,
    extra_env: dict[str, str] | None = None,
    private_index: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run `git -C root args...` and return the result as text; raise GitError on failure when `check`.

    stdout is decoded with surrogateescape because it carries paths, and a file name is any bytes, not
    necessarily UTF-8. The escaped str is what `os.fsdecode` gives, so it names the same file on disk.
    File contents are read with `read_file_at` or `read_working_file` instead. `private_index` runs git
    on a copy of the index, for `git diff` (`_copy_index`).
    """
    result = _run_git_bytes(
        root, *args, check=check, timeout=timeout, extra_env=extra_env, private_index=private_index
    )
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        result.stdout.decode("utf-8", errors="surrogateescape"),
        result.stderr.decode("utf-8", errors="replace"),
    )


def _run_git_bytes(
    root: Path,
    *args: str,
    check: bool = True,
    timeout: float | None = GIT_TIMEOUT,
    extra_env: dict[str, str] | None = None,
    private_index: bool = False,
) -> subprocess.CompletedProcess[bytes]:
    # An fsmonitor answers "what changed?" for git, so one the repo configures (any command the agent
    # likes) could hide changes from `git diff` and `git status`. Without it git looks at the files.
    argv = ["git", "-C", str(root), "-c", "core.fsmonitor=false"]
    argv += [*_NO_SPLIT_INDEX, *args] if private_index else args
    try:
        env = _neutralize_filters(root, timeout) or dict(os.environ)
        # `git status` writes refreshed stat data back to the index when it can take the lock, unless
        # told not to. A review only looks: the user's index stays byte for byte as it was.
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env.update(extra_env or {})
        with contextlib.ExitStack() as stack:
            if private_index:
                env.update(stack.enter_context(_copy_index(root)))
            result = procs.run_process(argv, cwd=root, timeout=timeout, env=env)
    except (OSError, procs.ProcessTimeout) as exc:
        raise GitError(f"git {' '.join(args)}: {exc}") from exc
    if check and result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        raise GitError(f"git {' '.join(args)}: {stderr}")
    return result


@contextmanager
def _copy_index(root: Path) -> Iterator[dict[str, str]]:
    """Yield the environment that points git at a throwaway copy of the user's index.

    `git diff` writes refreshed stat data back to the index whenever it found a file whose timestamps
    changed but whose content did not, and unlike `git status` it ignores GIT_OPTIONAL_LOCKS (git 2.39).
    On a copy the refresh lands in the copy. A missing index is what git reads as an empty one.

    The copy keeps the index's mtime (`copy2`). git decides whether a file whose size and mtime match
    its index entry may have changed by comparing the file's mtime with the index file's own mtime (the
    racy-clean check). A copy with a fresh mtime makes an edit written in the same second as the index
    look older than the index, so git trusts the stale stat data and the diff, the name-status and the
    `--stat` block flip between calls. Residual: a non-git tool that bumps `.git/index`'s mtime without
    rewriting it can still flip the diff. git is wrong in that state itself, and the result is a spurious
    re-review, never a reused pass.
    """
    index = root / run_git(root, "rev-parse", "--git-path", "index").stdout.strip()
    with tempfile.TemporaryDirectory(prefix="review-loop-index-") as scratch:
        copy = Path(scratch) / "index"
        if index.is_file():
            shutil.copy2(index, copy)
        yield {"GIT_INDEX_FILE": str(copy)}


def _neutralize_filters(root: Path, timeout: float | None) -> dict[str, str] | None:
    """Return an environment that turns every configured filter driver into a no-op, or None if none is.

    A clean filter decides what git compares a working file as, so one that prints the committed text
    (`git show HEAD:<path>`) hides any edit from `git diff` and `git status`, and the snapshot overlay
    then leaves the judges the committed file. With `cat` git compares the bytes on disk. git looks at a
    file's content only when its stat data changed, so a filtered file nobody touched (an LFS object) is
    not reported. A `process` filter takes precedence over `clean`, hence the empty one; `required=false`
    keeps git from failing on a filter that is no longer there.

    Passed as GIT_CONFIG_KEY_<n> variables (git 2.31+) rather than `-c`: `-c` splits at the first `=`,
    and a driver may be named `a=b`, which `-c` would silently misread. Looked up on every call rather
    than cached: a gate check runs the agent's code, which can add a driver halfway through a review.
    """
    result = procs.run_process(
        ["git", "-C", str(root), "config", "--name-only", "-z", "--get-regexp", r"^filter\."],
        cwd=root,
        timeout=timeout,
    )
    # 1 is "no such key". Any other failure is a config git cannot read, and the command it was for
    # fails on the same config, so there is no comparison for a filter to falsify.
    if result.returncode != 0:
        return None
    keys = result.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    # The driver name is the subsection, which may itself contain dots: filter.<name>.<key>.
    names = sorted({k.removeprefix("filter.").rpartition(".")[0] for k in keys if k})
    if not names:
        return None
    env = dict(os.environ)
    count = int(env["GIT_CONFIG_COUNT"]) if env.get("GIT_CONFIG_COUNT", "").isdigit() else 0
    for name in names:
        for key, value in (
            ("clean", "cat"),
            ("smudge", "cat"),
            ("process", ""),
            ("required", "false"),
        ):
            env[f"GIT_CONFIG_KEY_{count}"] = f"filter.{name}.{key}"
            env[f"GIT_CONFIG_VALUE_{count}"] = value
            count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env


def read_filter_config(root: Path) -> str:
    """Return git's content-conversion setup as text: every `filter.*` entry and the attributes files.

    `pin` freezes it and the gate blocks when it differs. Neutralizing the drivers (`_neutralize_filters`)
    is not enough on its own: git rereads a file only when its stat data changed, so a file edited and
    then `git add`ed while a hiding clean filter was active is recorded as clean, and nothing git reports
    afterwards shows the edit. `list_raw_changes` rehashes every file, which catches that once the
    filter is gone, but not for a file still under a filter: it leaves those out, or every Git LFS or
    git-crypt file would read as changed. The pin covers them.

    The entries come from every scope except the command line (`git -c`, `GIT_CONFIG_COUNT`): that one
    belongs to the process, not to anything the agent leaves behind, and differs between the shell that
    pinned and the hook. Not run through `run_git`, whose neutralizing entries are command-scope too.
    The attributes files are read by content, under a label rather than their path, since `$HOME` can
    differ between those two as well. "" when nothing is configured, which is what a task pinned before
    this was recorded holds (`state._upgrade_task`).
    """
    result = procs.run_process(
        [
            "git",
            "-C",
            str(root),
            "config",
            "-z",
            "--show-scope",
            "--get-regexp",
            r"^filter\.|^core\.attributesfile$",
        ],
        cwd=root,
        timeout=GIT_TIMEOUT,
    )
    # 1 is "no such key".
    if result.returncode not in (0, 1):
        raise GitError(
            f"git config --get-regexp: {result.stderr.decode('utf-8', errors='replace').strip()}"
        )
    fields = result.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    lines: list[str] = []
    attributes_file: str | None = None
    # -z with --show-scope: `scope NUL name LF value NUL`, and no LF when the key has no value.
    for scope, entry in zip(fields[0::2], fields[1::2], strict=False):
        if scope == "command":
            continue
        name, has_value, value = entry.partition("\n")
        if name == "core.attributesfile":
            attributes_file = value if has_value else None
        # json.dumps keeps a value with a line feed on one line, so no value can pass for two entries.
        lines.append(f"{scope}: {name} = {json.dumps(value) if has_value else '(no value)'}")
    if attributes_file is not None:
        global_attributes = root / os.path.expanduser(attributes_file)
    else:
        # git's default when core.attributesFile is unset.
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        global_attributes = Path(xdg) / "git" / "attributes"
    info_attributes = run_git(root, "rev-parse", "--git-path", "info/attributes").stdout.strip()
    for label, path in (
        ("global attributes file", global_attributes),
        ("info/attributes", root / info_attributes),
    ):
        # Followed, as git follows it; a FIFO reads as absent instead of hanging the hook.
        content = read_working_file(root, str(path), follow=True)
        if content is not None:
            # The length, so text in one file cannot pass for the other file's header and content.
            lines.append(f"--- {label} ({len(content)} bytes) ---")
            lines.append(content.decode("utf-8", errors="replace"))
    return "\n".join(lines)


def find_repo_root(start: Path) -> Path | None:
    """Return the top-level directory of the repo containing `start`, or None outside a repo."""
    if not start.is_dir():
        return None
    result = run_git(start, "rev-parse", "--show-toplevel", check=False)
    return Path(result.stdout.strip()) if result.returncode == 0 else None


def read_head_sha(root: Path) -> str:
    """Return the commit HEAD points at."""
    return run_git(root, "rev-parse", "--verify", "HEAD").stdout.strip()


def find_head_sha(root: Path) -> str:
    """Return the commit HEAD points at, or "" before the first commit."""
    return run_git(root, "rev-parse", "--verify", "-q", "HEAD", check=False).stdout.strip()


def resolve_ref(root: Path, ref: str) -> str:
    """Return the commit sha for `ref`."""
    return run_git(root, "rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()


def iter_untracked_files(root: Path) -> Iterator[str]:
    """Yield every untracked, non-ignored file or symlink, sorted, with directory entries expanded.

    git lists an untracked nested repository as one directory entry (`vendor/lib/`) and does not look
    inside it. Its files are expanded here, without its `.git`, because skipping the entry would pass a
    review of content no judge saw, and treating it as a file crashes every reader of the list.
    """
    out = run_git(root, "ls-files", "--others", "--exclude-standard", "-z").stdout
    found: list[str] = []
    for entry in (p for p in out.split("\0") if p):
        if not entry.endswith("/"):
            found.append(entry)
            continue
        for dirpath, dirnames, filenames in os.walk(root / entry):
            here = Path(dirpath)
            # os.walk does not follow a symlinked directory; it is copied and hashed as a link.
            links = [d for d in dirnames if (here / d).is_symlink()]
            dirnames[:] = [d for d in dirnames if d != ".git" and d not in links]
            for name in links + filenames:
                # A worktree or submodule has a `.git` file instead. A FIFO, socket or device is not
                # content (git does not list one either), and opening a FIFO would hang the hook.
                if name != ".git" and classify_path(here / name) in ("file", "link"):
                    found.append((here / name).relative_to(root).as_posix())
    yield from sorted(found)


def classify_path(path: Path) -> str | None:
    """Return "file", "link", "dir" or "other" for what is at `path` itself (not followed), or None."""
    try:
        mode = os.lstat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(mode):
        return "link"
    if stat.S_ISREG(mode):
        return "file"
    return "dir" if stat.S_ISDIR(mode) else "other"


def read_working_file(root: Path, rel: str, *, follow: bool = False) -> bytes | None:
    """Return the bytes of the regular file `rel` in the working tree, or None when it is not one.

    A symlink reads as None unless `follow`, and a FIFO, socket or device is never opened (a FIFO
    blocks the reader forever): those read as None, like a missing path. Raises UnreadableFile on a
    permission error.
    """
    path = root / rel
    if follow:
        if not path.is_file():  # follows the link; False for a FIFO, a directory, a dangling link
            return None
    elif classify_path(path) != "file":
        return None
    try:
        # O_NONBLOCK and the fstat below cover a path swapped for a FIFO between the check and the open:
        # the open does not block and the FIFO is not read.
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | (0 if follow else os.O_NOFOLLOW))
    except PermissionError as exc:
        raise UnreadableFile(rel) from exc
    except (FileNotFoundError, NotADirectoryError):
        return None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return handle.read()


def list_changes_since(root: Path, base: str) -> list[Change]:
    """Return every path that differs from `base`: committed, staged, unstaged and untracked."""
    out = run_git(root, "diff", "--name-status", "-M", "-z", base, private_index=True).stdout.split(
        "\0"
    )
    changes: list[Change] = []
    i = 0
    while i < len(out) and out[i]:
        status = out[i][0]
        if status in "RC":
            old, new = out[i + 1], out[i + 2]
            changes.append(Change("M", new, old))
            i += 3
        else:
            changes.append(Change(status if status in "AD" else "M", out[i + 1], out[i + 1]))
            i += 2
    seen = {c.path for c in changes}
    changes += [Change("M", p, p) for p in list_raw_changes(root, base) if p not in seen]
    seen = {c.path for c in changes}
    changes += [Change("A", p, p) for p in iter_untracked_files(root) if p not in seen]
    return changes


def list_raw_changes(root: Path, base: str) -> list[str]:
    """Return files tracked at `base` whose bytes on disk differ from it, found without git's stat cache.

    git rehashes a file only when its stat data differs from what the index records, so an edit `git
    add`ed while a hiding clean filter was active, with the filter removed again afterwards, is recorded
    as clean and no `git diff` shows it. A throwaway index read from `base` holds no stat data, so the
    refresh hashes every file (with filters neutralized, so the bytes on disk) and `diff-files` names
    the ones that differ. The user's index is never read or written for this, and it costs one hash of
    every tracked file per call.

    Left out: files that carry a filter attribute now. Their stored form is not their bytes on disk (an
    LFS pointer, an encrypted blob), so every one would read as changed. The filter setup they go
    through is pinned (`read_filter_config`), and an edit to one is still seen whenever git rereads it.
    Also left out: paths with no file or symlink on disk. A deletion or type change git sees from
    `lstat` alone, and a path a sparse checkout leaves out is not a change.
    """
    with tempfile.TemporaryDirectory(prefix="review-loop-index-") as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}
        run_git(root, *_NO_SPLIT_INDEX, "read-tree", base, extra_env=env)
        # Hashing the whole tree is slow on a big repo, not stuck: bounded only by the review's deadline.
        run_git(
            root, *_NO_SPLIT_INDEX, "update-index", "-q", "--refresh", extra_env=env, timeout=None
        )
        out = run_git(
            root, *_NO_SPLIT_INDEX, "diff-files", "-z", "--name-only", extra_env=env
        ).stdout
    paths = [p for p in out.split("\0") if p and classify_path(root / p) in ("file", "link")]
    filtered: set[str] = set()
    for start in range(0, len(paths), 200):
        fields = run_git(root, "check-attr", "-z", "filter", "--", *paths[start : start + 200])
        values = fields.stdout.split("\0")
        # -z output is `path NUL attribute NUL value NUL`. Set or unset names no driver; git runs none.
        for path, value in zip(values[0::3], values[2::3], strict=False):
            if value not in ("unspecified", "unset", "set"):
                filtered.add(path)
    return sorted(p for p in paths if p not in filtered)


def list_changed_files(root: Path, base: str) -> list[str]:
    """Return the paths of `list_changes_since`, sorted."""
    return sorted(c.path for c in list_changes_since(root, base))


def has_uncommitted_changes(root: Path) -> bool:
    """Return whether tracked files differ from HEAD (staged or not); untracked files do not count."""
    return bool(run_git(root, "status", "--porcelain", "--untracked-files=no").stdout.strip())


def has_work_changes(
    root: Path, since: str | None = None, ignore_prefix: str = ".review-loop/"
) -> bool:
    """Return whether the tree differs from HEAD in anything but `ignore_prefix` (tracked or untracked).

    With `since` (a commit sha, "" for "before the first commit"), commits made after it count too:
    `reset` records where HEAD was, so work committed after a reset is not mistaken for no work.
    """
    if since is not None and _has_commits_since(root, since, ignore_prefix):
        return True
    if any(not p.startswith(ignore_prefix) for p in list_hidden_changes(root)):
        return True
    lines = run_git(root, "status", "--porcelain", "-z", "--untracked-files=no").stdout.split("\0")
    if any(line[3:] and not line[3:].startswith(ignore_prefix) for line in lines if line):
        return True
    if any(not p.startswith(ignore_prefix) for p in iter_untracked_files(root)):
        return True
    # Last, as the costly one: an edit the stat cache records as clean is work too.
    head = find_head_sha(root)
    return bool(head) and any(not p.startswith(ignore_prefix) for p in list_raw_changes(root, head))


def _has_commits_since(root: Path, since: str, ignore_prefix: str) -> bool:
    head = find_head_sha(root)
    if head == since:
        return False
    if not (head and since):
        return True  # the first commit since, or a branch with none: the history moved either way
    result = run_git(root, "diff", "--name-only", "-z", since, head, check=False)
    if result.returncode != 0:
        return (
            True  # `since` is gone (history rewritten): what changed cannot be shown to be nothing
        )
    return any(p and not p.startswith(ignore_prefix) for p in result.stdout.split("\0"))


def read_file_at(root: Path, rev: str, path: str) -> str | None:
    """Return the text of `path` at `rev` (undecodable bytes replaced), or None when it did not exist."""
    # A lenient decode: a test file in Latin-1 is still a test file to compare.
    result = _run_git_bytes(root, "show", f"{rev}:{path}", check=False)
    return result.stdout.decode("utf-8", errors="replace") if result.returncode == 0 else None


def list_hidden_changes(root: Path) -> list[str]:
    """Return tracked paths git was told not to look at whose file on disk differs from the index.

    `git update-index --skip-worktree` or `--assume-unchanged` makes `git diff` and `git status` skip a
    path, so an edit to it would reach no judge and no gate check. `git ls-files -v` tags such an entry
    `S` (skip-worktree) or in lowercase (assume-unchanged). A sparse checkout flags the paths it leaves
    out the same way but leaves no file there, so a flagged path with nothing on disk is not a change;
    the index, which the judges' snapshot and any commit use, still has the file.

    Raises UnreadableFile for a flagged file the agent made unreadable, as `fingerprint_changes` does.
    """
    out = run_git(root, "ls-files", "-v", "-s", "-z").stdout
    hidden: list[str] = []
    to_hash: dict[str, str] = {}  # path -> index blob, for regular files
    for entry in (e for e in out.split("\0") if e):
        head, rel = entry.split("\t", 1)
        tag, mode, blob, _ = head.split(" ")
        if not (tag == "S" or tag.islower()):
            continue
        kind = classify_path(root / rel)
        if kind is None:
            continue
        if mode == "120000":
            target = _run_git_bytes(root, "cat-file", "blob", blob).stdout
            if kind != "link" or os.fsencode(os.readlink(root / rel)) != target:
                hidden.append(rel)
        elif kind == "file":
            read_working_file(root, rel)  # UnreadableFile on a permission error: blocks
            to_hash[rel] = blob
        else:
            hidden.append(rel)
    # hash-object converts line endings as `git add` would, so the hashes compare. Filters are not run
    # (`run_git` neutralizes them), so a filter cannot make an edited file hash as the indexed one.
    paths = list(to_hash)
    for start in range(0, len(paths), 200):
        chunk = paths[start : start + 200]
        hashes = run_git(root, "hash-object", "--", *chunk).stdout.split()
        hidden += [rel for rel, sha in zip(chunk, hashes, strict=True) if sha != to_hash[rel]]
    return sorted(hidden)


def list_ignored_autoloaded(root: Path) -> list[str]:
    """Return ignored, untracked files that match `AUTOLOADED_FILES`, sorted.

    `--directory` reports an ignored directory as one `dir/` entry instead of listing what is in it.
    """
    out = run_git(root, "ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory").stdout
    return sorted(
        p
        for p in out.split("\0")
        if p
        and not p.endswith("/")
        and any(fnmatch.fnmatchcase(p.rpartition("/")[2], pat) for pat in AUTOLOADED_FILES)
    )


def fingerprint_changes(root: Path, base: str) -> str:
    """Return a hash of everything that differs from `base`, including untracked files' contents.

    Raises UnreadableFile for a changed file the agent made unreadable or replaced with a FIFO, socket or
    device. Checked first, because git fails on either with an error that would otherwise read as an
    environment failure, which allows the stop unreviewed.
    """
    changes = list_changes_since(root, base)
    for change in changes:
        procs.check_deadline()
        if classify_path(root / change.path) == "other":
            raise UnreadableFile(change.path, "it is not a regular file; remove it or replace it")
        read_working_file(root, change.path)
    # Bytes, not text: `--binary` output is not valid UTF-8. An external diff or a textconv driver (both
    # repo config) would print what it likes instead of the patch, nothing at all if it wants an edit made
    # after a pass to read as no change.
    digest = hashlib.sha256(
        _run_git_bytes(
            root, "diff", "--binary", "--no-ext-diff", "--no-textconv", base, private_index=True
        ).stdout
    )
    # The diff trusts git's stat cache, so an edit it records as clean (`list_raw_changes`) is not in it;
    # every changed path's bytes on disk are. Untracked files are among them.
    for change in changes:
        procs.check_deadline()
        _hash_working_path(digest, root, change.path)
    # `git diff` skips these, so without them an edit hidden after a pass would read as no change.
    for rel in list_hidden_changes(root):
        digest.update(b"\0hidden")
        _hash_working_path(digest, root, rel)
    # Ignored, so not in the diff, but the gate blocks on them: one added after a pass must not read as
    # no change, or the pass would be reused without the gate ever running.
    for rel in list_ignored_autoloaded(root):
        digest.update(b"\0ignored")
        _hash_working_path(digest, root, rel)
    # The gate blocks on a change to it, so one made after a pass must not reuse the pass either.
    digest.update(b"\0filters\0" + os.fsencode(read_filter_config(root)))
    return digest.hexdigest()


def _hash_working_path(digest: "hashlib._Hash", root: Path, rel: str) -> None:
    digest.update(b"\0" + os.fsencode(rel) + b"\0")
    path = root / rel
    # Kind and owner-exec bit come from one lstat. They are not in the bytes: a chmod +x, or a file
    # swapped for a symlink to its own text, changes what the gate runs but not what is read below.
    try:
        mode = os.lstat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        digest.update(b"absent\0")
        return
    if stat.S_ISLNK(mode):
        digest.update(b"link\0" + os.fsencode(os.readlink(path)))
    elif stat.S_ISREG(mode):
        digest.update(b"exec\0" if mode & stat.S_IXUSR else b"file\0")
        digest.update(read_working_file(root, rel) or b"")
    else:
        digest.update(b"dir\0" if stat.S_ISDIR(mode) else b"other\0")


def _overlay_changes(root: Path, target: Path) -> None:
    """Copy uncommitted and untracked changes from `root` onto the checkout at `target`.

    Only regular files and symlinks are content: anything else at a changed path (nothing, a directory,
    a FIFO) means the file is gone. So a path that changed type (a file replaced by a directory or the
    other way round, a file by a symlink) is the deletion plus additions it is. Every deletion is done
    first, so no addition finds the old file or directory in its way.
    """
    changes = list_changes_since(root, "HEAD")
    for change in changes:
        procs.check_deadline()
        # A deleted file, or the old name of a rename, is gone from the working tree.
        for name in {change.path, change.old}:
            stale = target / name
            if classify_path(root / name) not in ("file", "link") and classify_path(stale) in (
                "file",
                "link",
            ):
                stale.unlink()
    for change in changes:
        procs.check_deadline()
        src, dst = root / change.path, target / change.path
        kind = classify_path(src)
        if kind not in ("file", "link"):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if classify_path(dst) == "dir":  # a tracked directory the agent replaced with this file
            shutil.rmtree(dst)
        elif classify_path(dst) is not None:
            dst.unlink()
        if kind == "link":
            os.symlink(os.readlink(src), dst)
            continue
        content = read_working_file(root, change.path)
        if content is not None:
            dst.write_bytes(content)
            shutil.copymode(src, dst)


@contextmanager
def checkout_snapshot(root: Path, parent: Path, base: str, name: str = "work") -> Iterator[Path]:
    """Yield a throwaway clone of `root` as it is on disk now, at `parent/name`; always removed on exit.

    A clone, not a worktree: a worktree shares the user's refs (a judge's `git tag` or `git stash` would
    land in the user's repo), runs the user's checkout hooks, and leaves an entry in `git worktree list`
    when the process dies. `--no-hardlinks` keeps the clone's object store its own, and the clone gets
    no remote, so nothing a judge does in it reaches `root`. `base` must be in it, because the judges
    are told to run `git diff <base>`.
    """
    path = parent / name
    try:
        # The local clone copies the whole object store, so a detached HEAD and the base are present
        # even when no branch points at them.
        run_git(
            root,
            "clone",
            "--quiet",
            "--no-hardlinks",
            "--no-checkout",
            "-c",
            "core.hooksPath=/dev/null",
            str(root),
            str(path),
            timeout=None,
        )
        run_git(path, "remote", "remove", "origin")
        run_git(path, "checkout", "--quiet", "--detach", read_head_sha(root), timeout=None)
        if run_git(path, "cat-file", "-e", f"{base}^{{commit}}", check=False).returncode != 0:
            raise GitError(f"the pinned base {base} is not in the snapshot of {root}")
        _overlay_changes(root, path)
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)

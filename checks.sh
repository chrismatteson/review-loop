#!/usr/bin/env bash
# Runs every check for this package: tests, formatting, lint, types, shellcheck.
# Needs python3 (and uv if present), shellcheck, and ffmpeg/ffprobe with drawtext plus a TrueType font fontconfig can find (e.g. fonts-dejavu-core) for the media-check tests; it does not need git, so it works from a
# plain copy of the package. Safe to rerun: the venv is reused when it works and synced to the lock.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

python=.venv/bin/python

# A .venv copied from another path or machine can point at an interpreter that is not here, so
# rebuild it when it cannot start. Tools are run as `python -m <tool>` rather than through bin/
# scripts because those scripts' shebangs keep the absolute path the venv was created at.
if ! "$python" -c pass 2>/dev/null; then
    rm -rf .venv
    if command -v uv >/dev/null; then
        uv venv --quiet .venv
    else
        python3 -m venv .venv
    fi
fi

# requirements-dev.txt pins every package, transitive ones included, with hashes. `uv pip sync`
# also removes anything not in it; pip cannot, so the comparison below catches a drifted venv.
if command -v uv >/dev/null; then
    uv pip sync --quiet --require-hashes --python "$python" requirements-dev.txt
    installed=$(uv pip freeze --python "$python")
else
    "$python" -m pip --version >/dev/null 2>&1 || "$python" -m ensurepip --upgrade >/dev/null
    "$python" -m pip install --quiet --disable-pip-version-check --require-hashes --no-deps -r requirements-dev.txt
    installed=$("$python" -m pip freeze)
fi

# Prints `name==version` lines with names normalised (PEP 503), so uv and pip output compare equal.
normalise() {
    awk -F'==' '{ name = tolower($1); gsub(/[-_.]+/, "-", name); print name "==" $2 }' | sort
}
pinned=$(grep -E '^[A-Za-z0-9]' requirements-dev.txt | sed 's/ .*//' | normalise)
if [ "$(normalise <<<"$installed")" != "$pinned" ]; then
    echo "checks.sh: .venv does not match requirements-dev.txt; delete .venv and rerun" >&2
    diff <(normalise <<<"$installed") <(echo "$pinned") >&2 || true
    exit 1
fi

"$python" -m pytest -q
"$python" -m ruff format --check .
"$python" -m ruff check .
"$python" -m mypy .

# Every file with a shell shebang, found by content because not every script ends in .sh. The venv
# is third-party and bench/cases is fixture data, so both are left out.
shell_files=()
while IFS= read -r -d '' file; do
    if head -n 1 "$file" | grep -qE '^#!.*\b(ba|da|k)?sh\b'; then
        shell_files+=("$file")
    fi
done < <(find . \( -path ./.venv -o -path ./bench/cases \) -prune -o -type f -print0)
shellcheck "${shell_files[@]}"

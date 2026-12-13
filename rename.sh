#!/usr/bin/env bash
# Renames the product: every path and file naming it, in each of its spellings, then reformats.
# Usage: bash rename.sh OLD NEW   (lower-case words joined by hyphens, e.g. review-loop and the new name)
# A name has four spellings: `name-two` (command, skill, plugin, `.name-two/`), `name_two` (Python
# package and identifiers), `NAME_TWO` (environment variables) and `Name-two` (start of a sentence).
# Records are left as they were written: recorded evidence (bench/runs/ and docs/evidence/*/run*/)
# names what ran at the time, and bench/report.py reads an old run under the current name;
# docs/naming.md records how the names were chosen and checked, which a rename does not make true of
# the new one. Update docs/naming.md by hand.
# Hand-written docs never spell a product name in a code span in a statement citing a recorded run
# (the Runs table in bench/RESULTS.md carries each run's recorded name), so this rewrite stays true.
# Third-party names that contain ours (`protected` below, e.g. a link to another project's repository)
# are left as written: a rename would turn their URLs into dead links.
# Works on a git checkout or a plain copy of this directory; git picks up the moves as renames.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [ "$#" -ne 2 ]; then
    echo "usage: bash rename.sh OLD NEW" >&2
    exit 2
fi
old=$1
new=$2
for name in "$old" "$new"; do
    if ! [[ $name =~ ^[a-z][a-z0-9]*(-[a-z0-9]+)*$ ]]; then
        echo "rename.sh: '$name' is not lower-case words joined by hyphens ([a-z][a-z0-9]*(-[a-z0-9]+)*)" >&2
        exit 2
    fi
done
if [ "$old" = "$new" ]; then
    echo "rename.sh: OLD and NEW are the same" >&2
    exit 2
fi
old_id=${old//-/_}
new_id=${new//-/_}

# The formatter is needed afterwards (a name of another length moves line breaks), so find it before
# changing anything. The pinned one in .venv first, as checks.sh uses.
if .venv/bin/python -m ruff --version >/dev/null 2>&1; then
    ruff=(.venv/bin/python -m ruff)
elif command -v ruff >/dev/null; then
    ruff=(ruff)
elif python3 -m ruff --version >/dev/null 2>&1; then
    ruff=(python3 -m ruff)
else
    echo "rename.sh: ruff not found; run checks.sh once (it builds .venv) or put ruff on PATH" >&2
    exit 1
fi

# Tool caches and the venv are not ours and are rebuilt; .git holds history, not the product; recorded
# evidence is a record (see the top of this file).
skip=(.git .venv __pycache__ .mypy_cache .ruff_cache .pytest_cache)
not_skipped=()
for dir in "${skip[@]}"; do
    not_skipped+=(! -path "*/$dir/*" ! -name "$dir")
done
not_recorded=(! -path "./bench/runs/*" ! -path "./docs/evidence/*/run*" ! -path "./docs/naming.md")

# Every file and directory, outside the skipped and recorded ones.
list_paths() {
    find . -depth -mindepth 1 "${not_skipped[@]}" "${not_recorded[@]}" "$@" -print0
}

if [ -z "$(list_paths \( -name "*$old*" -o -name "*$old_id*" \) | head -c 1)" ] &&
    ! list_paths -type f | xargs -0 --no-run-if-empty grep -qI -e "$old" -e "$old_id" --; then
    echo "rename.sh: '$old' does not occur here; nothing to rename" >&2
    exit 1
fi

# -depth lists a directory after the paths inside it, so each path is moved before its parent is.
while IFS= read -r -d '' path; do
    base=$(basename "$path")
    renamed=${base//"$old"/"$new"}
    renamed=${renamed//"$old_id"/"$new_id"}
    mv "$path" "$(dirname "$path")/$renamed"
done < <(list_paths \( -name "*$old*" -o -name "*$old_id*" \))

# Each protected name is swapped for a token before the substitution and back after it. The token is
# digits and @ only, so it holds none of the four spellings of any name (a name starts with a letter).
protected=(hamelsmu/claude-review-loop)
mask=()
unmask=()
for i in "${!protected[@]}"; do
    mask+=(-e "s|${protected[$i]}|@@$i@@|g")
    unmask+=(-e "s|@@$i@@|${protected[$i]}|g")
done

# -I skips binary files; only files that name the old product are rewritten.
list_paths -type f |
    xargs -0 --no-run-if-empty grep -lIZ -e "$old" -e "$old_id" -e "${old_id^^}" -e "${old^}" -- |
    xargs -0 --no-run-if-empty sed -i "${mask[@]}" \
        -e "s/$old/$new/g; s/$old_id/$new_id/g; s/${old_id^^}/${new_id^^}/g; s/${old^}/${new^}/g" \
        "${unmask[@]}"

# A new name can sort differently among the imports, so re-sort them, then reformat.
"${ruff[@]}" check --quiet --fix --select I .
"${ruff[@]}" format --quiet .

# bench/RESULTS.md is generated from bench/runs/ (which keeps the old name, as do the block reasons
# quoted there) and the hand-written bench/ANALYSIS.md (which the substitution above rewrote), so it is
# regenerated rather than substituted.
python=python3
if [ -x .venv/bin/python ]; then python=.venv/bin/python; fi
"$python" bench/report.py --all >bench/RESULTS.md
echo "renamed $old to $new; run: bash checks.sh"

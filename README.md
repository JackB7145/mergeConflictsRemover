# Merge Conflicts Remover

Resolve git merge conflicts in one command by keeping **one side** of every conflict block: your branch (`ours`) or the branch you are merging in (`theirs`).

Works with **any branch names**. The labels git writes into the markers (`<<<<<<< HEAD`, `>>>>>>> feature/login`) are read from the file, so nothing is hardcoded.

> **Warning:** the side you don't keep is thrown away for every conflict the tool resolves. Run with `--dry-run` first, and commit or stash anything you care about.

## Install

```bash
pip install git+https://github.com/JackB7145/mergeConflictsRemover.git
```

Or run it straight from a clone with `python merge_conflicts_remover.py`. Python 3.9+, no dependencies.

## Usage

Run it in the middle of a merge, from inside the repository:

```bash
git merge feature-branch          # conflicts!
mcr --dry-run                     # see what would change
mcr --keep theirs --stage         # keep feature-branch's side and git add the fixed files
git commit
```

With no file arguments, `mcr` fixes every file git reports as conflicted. You can also pass files explicitly:

```bash
mcr src/app.py config.json --keep ours
mcr conflicted.txt -o resolved.txt   # write elsewhere instead of editing in place
mcr --check                          # exit 1 if any conflict markers remain (handy in CI or a pre-commit hook)
```

| Option | Meaning |
|---|---|
| `--keep ours\|theirs` | Side to keep (default `ours`). During `git merge X`, `ours` is your current branch and `theirs` is `X`. |
| `--ours NAME` | Only resolve blocks whose `<<<<<<<` label is `NAME` (for example `HEAD`). |
| `--theirs NAME` | Only resolve blocks whose `>>>>>>>` label is `NAME` (for example `dev-branch`). |
| `-o, --output FILE` | Write the result to `FILE` (or `-` for stdout) instead of editing in place. |
| `-n, --dry-run` | Report what would change without writing anything. |
| `--check` | Report files that still contain conflict markers; change nothing. |
| `--stage` | `git add` each file once it has no conflicts left. |

Blocks that don't match `--ours` / `--theirs` are left untouched and reported with their line numbers, and the exit code is `1` so scripts notice.

Both conflict styles are supported: the default `merge` style and `diff3` / `zdiff3` (the `|||||||` base section is dropped). Line endings (LF or CRLF) are preserved.

## Configuring branch names

Settings are read in this order; the first one set wins:

1. Command-line flags (`--keep`, `--ours`, `--theirs`)
2. Environment variables: `MCR_KEEP`, `MCR_OURS`, `MCR_THEIRS`
3. A config file in the current folder or any parent folder: `.mcr.toml`, or a `[tool.mcr]` table in `pyproject.toml` (Python 3.11+)

```toml
# .mcr.toml
keep = "theirs"
ours = "dev-branch"
theirs = "feature-branch"
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Everything resolved (or `--check` found no markers) |
| 1 | Some blocks were left untouched, or `--check` found markers |
| 2 | Error: malformed markers, unreadable file, or not in a git repository |

## Tests

```bash
python -m unittest discover -s tests -v
```

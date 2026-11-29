"""Resolve Git merge conflicts by keeping one side of every conflict block.

Any branch names work: the markers git writes (``<<<<<<< HEAD``,
``>>>>>>> feature/login``, ...) are read from the file itself. Branch names
can optionally be pinned through the command line, environment variables or
a config file, so only blocks between those branches are resolved.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - older Pythons skip config files
    tomllib = None

__version__ = "2.0.0"

OURS_MARKER = "<<<<<<<"
BASE_MARKER = "|||||||"  # only present with merge.conflictStyle=diff3/zdiff3
SPLIT_MARKER = "======="
THEIRS_MARKER = ">>>>>>>"

CONFIG_FILES = (".mcr.toml", "pyproject.toml")
ENV_KEEP, ENV_OURS, ENV_THEIRS = "MCR_KEEP", "MCR_OURS", "MCR_THEIRS"


class ConflictError(ValueError):
    """The file has malformed conflict markers."""


@dataclass
class Settings:
    keep: str = "ours"           # "ours" or "theirs"
    ours: str | None = None      # label after <<<<<<< (e.g. HEAD, feature-branch)
    theirs: str | None = None    # label after >>>>>>> (e.g. dev-branch)


@dataclass
class Result:
    text: str
    resolved: int = 0
    skipped: list[int] = field(default_factory=list)  # 1-based start lines left as-is


def _marker(line: str, marker: str) -> str | None:
    """Return the label if ``line`` is the given marker, else None."""
    body = line.rstrip("\r\n")
    if body == marker:
        return ""
    if body.startswith(marker + " "):
        return body[len(marker) + 1:].strip()
    return None


def _label_matches(label: str, wanted: str | None) -> bool:
    if wanted is None:
        return True
    # git may append extra text, e.g. ">>>>>>> 1a2b3c4 (Add login)"
    return label == wanted or label.split(" ", 1)[0] == wanted


def resolve_text(text: str, settings: Settings) -> Result:
    """Resolve every conflict block in ``text`` according to ``settings``."""
    if settings.keep not in ("ours", "theirs"):
        raise ValueError(f"keep must be 'ours' or 'theirs', not {settings.keep!r}")

    lines = text.splitlines(keepends=True)
    out: list[str] = []
    result = Result(text="")
    i = 0
    while i < len(lines):
        ours_label = _marker(lines[i], OURS_MARKER)
        if ours_label is None:
            out.append(lines[i])
            i += 1
            continue

        start = i
        ours, base, theirs = [], [], []
        section = ours
        i += 1
        theirs_label = None
        while i < len(lines):
            line = lines[i]
            if _marker(line, OURS_MARKER) is not None:
                raise ConflictError(f"line {i + 1}: new conflict starts before the one at line {start + 1} ends")
            if section is ours and _marker(line, BASE_MARKER) is not None:
                section = base
            elif section is not theirs and line.rstrip("\r\n") == SPLIT_MARKER:
                section = theirs
            elif section is theirs and (label := _marker(line, THEIRS_MARKER)) is not None:
                theirs_label = label
                break
            else:
                section.append(line)
            i += 1
        if theirs_label is None:
            raise ConflictError(f"line {start + 1}: conflict block is never closed with {THEIRS_MARKER}")
        i += 1  # skip the >>>>>>> line

        if _label_matches(ours_label, settings.ours) and _label_matches(theirs_label, settings.theirs):
            out.extend(ours if settings.keep == "ours" else theirs)
            result.resolved += 1
        else:
            out.extend(lines[start:i])
            result.skipped.append(start + 1)

    result.text = "".join(out)
    return result


def has_conflicts(text: str) -> bool:
    return any(_marker(line, OURS_MARKER) is not None for line in text.splitlines())


def load_settings(cli: argparse.Namespace, cwd: Path | None = None) -> Settings:
    """Merge settings with precedence: CLI flags > environment > config file > defaults."""
    settings = Settings()
    config = _read_config(cwd or Path.cwd())
    env = {"keep": os.environ.get(ENV_KEEP), "ours": os.environ.get(ENV_OURS), "theirs": os.environ.get(ENV_THEIRS)}
    for source in (config, env, {"keep": cli.keep, "ours": cli.ours, "theirs": cli.theirs}):
        for key, value in source.items():
            if value:
                setattr(settings, key, value)
    return settings


def _read_config(start: Path) -> dict:
    """Find .mcr.toml or [tool.mcr] in pyproject.toml in ``start`` or a parent folder."""
    if tomllib is None:
        return {}
    for folder in (start, *start.parents):
        for name in CONFIG_FILES:
            path = folder / name
            if not path.is_file():
                continue
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            table = data.get("tool", {}).get("mcr") if name == "pyproject.toml" else data
            if table:
                return {k: table.get(k) for k in ("keep", "ours", "theirs")}
    return {}


def conflicted_files() -> list[str]:
    """Files git currently reports as unmerged."""
    proc = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "not inside a git repository")
    return [line for line in proc.stdout.splitlines() if line]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mcr",
        description="Resolve git merge conflicts by keeping one side of every conflict block.",
        epilog=f"Settings can also come from ${ENV_KEEP}, ${ENV_OURS}, ${ENV_THEIRS}, "
               "a .mcr.toml file, or [tool.mcr] in pyproject.toml.",
    )
    p.add_argument("files", nargs="*", help="files to fix (default: every conflicted file git reports)")
    p.add_argument("--keep", choices=("ours", "theirs"), help="side to keep (default: ours)")
    p.add_argument("--ours", metavar="NAME", help="only resolve blocks whose <<<<<<< label is NAME (e.g. HEAD)")
    p.add_argument("--theirs", metavar="NAME", help="only resolve blocks whose >>>>>>> label is NAME")
    p.add_argument("-o", "--output", metavar="FILE", help="write to FILE instead of editing in place (one input file only; '-' for stdout)")
    p.add_argument("-n", "--dry-run", action="store_true", help="report what would change without writing")
    p.add_argument("--check", action="store_true", help="exit 1 if any file still has conflict markers; change nothing")
    p.add_argument("--stage", action="store_true", help="git add each file once it has no conflicts left")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        files = args.files or conflicted_files()
    except RuntimeError as exc:
        print(f"mcr: {exc}", file=sys.stderr)
        return 2
    if not files:
        print("mcr: no conflicted files")
        return 0
    if args.output and len(files) != 1:
        print("mcr: --output needs exactly one input file", file=sys.stderr)
        return 2

    if args.check:
        dirty = [f for f in files if has_conflicts(Path(f).read_text(encoding="utf-8"))]
        for f in dirty:
            print(f"{f}: has conflict markers")
        return 1 if dirty else 0

    settings = load_settings(args)
    status = 0
    for name in files:
        path = Path(name)
        try:
            with path.open(encoding="utf-8", newline="") as fh:
                original = fh.read()
            result = resolve_text(original, settings)
        except (OSError, UnicodeDecodeError, ConflictError) as exc:
            print(f"{name}: error: {exc}", file=sys.stderr)
            status = 2
            continue

        summary = f"{name}: kept {settings.keep} in {result.resolved} block(s)"
        if result.skipped:
            summary += f", left {len(result.skipped)} untouched (lines {', '.join(map(str, result.skipped))})"
            status = max(status, 1)
        print(summary, file=sys.stderr if args.output == "-" else sys.stdout)

        if args.dry_run:
            continue
        if args.output == "-":
            sys.stdout.write(result.text)
        else:
            target = Path(args.output) if args.output else path
            with target.open("w", encoding="utf-8", newline="") as fh:
                fh.write(result.text)
            if args.stage and not args.output and not result.skipped:
                subprocess.run(["git", "add", "--", name], check=False)
    return status


if __name__ == "__main__":
    sys.exit(main())

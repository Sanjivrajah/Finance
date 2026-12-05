#!/usr/bin/env python3
"""Report likely design drift in CSS and literal React UI code.

Run from the repository root. Pass files or directories to narrow the scan.
Exit codes: 0 clean, 1 findings, 2 missing or unreadable input.
"""

import argparse
import re
from pathlib import Path

SOURCE_TYPES = {".css", ".ts", ".tsx"}
SKIP_DIRECTORIES = {"node_modules", "dist", "assets", ".git"}
TOKEN_FILE = Path("frontend/src/styles/tokens.css").resolve()

HEX = re.compile(r"(?<![\w&])#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{4}|[0-9a-f]{3})(?![\w-])", re.I)
CSS_DECLARATION = re.compile(r"(?<![\w-])(?:--[\w-]+|[a-z][\w-]*)\s*:\s*([^{};]+)(?=[;}])", re.I)
CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
URL = re.compile(r"\burl\([^)]*\)", re.I)
REACT_COLOR = re.compile(
    r"(?:\b(?:\w*[Cc]olor|background|fill|stroke|border|boxShadow)\s*:\s*"
    r"|(?<![\w-])(?:color|fill|stroke|stopColor)\s*=\s*(?:\{\s*)?)"
    r"""(?P<quote>['"\x60])(?P<value>[^\n]*?)(?P=quote)"""
)
JSX_TEXT = re.compile(r">([^<>{}\n]+)<")
JSX_LABEL = re.compile(r"""(?<![\w-])(?:aria-label|title|placeholder)\s*=\s*(['"])([^\n]*?)\1""")
GENERIC_LABELS = {"ok", "submit", "confirm", "yes"}
BANNED_COPY = re.compile(
    r"\b(?:AI[- ]powered|agentic impact|LangGraph|Mermaid|something went wrong)\b",
    re.I,
)


def mask(match: re.Match[str]) -> str:
    """Blank a comment or URL while preserving line and column offsets."""
    return re.sub(r"[^\n]", " ", match.group(0))


def candidate_files(inputs: list[Path]) -> list[Path]:
    files: set[Path] = set()
    for source in inputs:
        if not source.exists():
            raise FileNotFoundError(f"input not found: {source}")
        if source.is_file():
            if source.suffix not in SOURCE_TYPES:
                raise ValueError(f"unsupported file type: {source}")
            files.add(source)
            continue
        for path in source.rglob("*"):
            if path.suffix not in SOURCE_TYPES or not path.is_file():
                continue
            if SKIP_DIRECTORIES.isdisjoint(path.relative_to(source).parts):
                files.add(path)
    return sorted(files)


def scan(path: Path) -> list[tuple[int, str]]:
    if path.resolve() == TOKEN_FILE:
        return []

    source = path.read_text(encoding="utf-8")
    if path.suffix == ".css":
        source = CSS_COMMENT.sub(mask, source)
        declarations = CSS_DECLARATION.finditer(source)
        values = [(match.start(1), match.group(1)) for match in declarations]
    else:
        values = [(match.start("value"), match.group("value")) for match in REACT_COLOR.finditer(source)]

    findings = []
    for offset, value in values:
        for match in HEX.finditer(URL.sub(mask, value)):
            line = source.count("\n", 0, offset + match.start()) + 1
            findings.append((line, f"{match.group()} uses a literal color. Use a shared token."))

    if path.suffix == ".tsx":
        texts = [(match.start(1), match.group(1)) for match in JSX_TEXT.finditer(source)]
        texts += [(match.start(2), match.group(2)) for match in JSX_LABEL.finditer(source)]
        for offset, value in texts:
            copy = value.strip()
            if copy.casefold() in GENERIC_LABELS or BANNED_COPY.search(copy):
                line = source.count("\n", 0, offset) + 1
                findings.append((line, f"Review owner-facing copy: {copy!r}"))

    return sorted(set(findings))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, default=[Path("frontend/src")])
    args = parser.parse_args()
    issue_count = 0
    try:
        for path in candidate_files(args.paths):
            for line, message in scan(path):
                print(f"{path}:{line}: {message}")
                issue_count += 1
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")

    print(f"{issue_count} design warning(s).")
    return int(issue_count > 0)


if __name__ == "__main__":
    raise SystemExit(main())

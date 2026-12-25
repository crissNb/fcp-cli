"""Structured errors with stable reason codes and exit codes for agent harnesses.

Every failure an agent can act on carries a ``code`` that never changes, a human
``message``, and a ``hint`` that says what to run or change next. Plain
``ValueError``/``FileNotFoundError`` raised anywhere in the package is mapped to
the same shape by :func:`describe_error`.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path
import subprocess
from typing import Any, Iterable
import xml.etree.ElementTree as ET

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_USAGE = 2
EXIT_NOT_FOUND = 3
EXIT_VALIDATION = 4
EXIT_TOOL = 5

EXIT_CODE_DOCS: dict[int, str] = {
    EXIT_OK: "success",
    EXIT_INTERNAL: "unexpected internal error (report it; retrying will not help)",
    EXIT_USAGE: "bad arguments or parameter values (fix the call, then retry)",
    EXIT_NOT_FOUND: "file, clip, effect, profile, or sound not found",
    EXIT_VALIDATION: "the result would be an invalid project, or a check failed (nothing was written)",
    EXIT_TOOL: "an external tool such as ffmpeg or Final Cut Pro is missing or failed",
}


class FcpCliError(ValueError):
    """Base error. Subclasses ``ValueError`` so existing callers keep working."""

    exit_code = EXIT_USAGE

    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid_value",
        hint: str | None = None,
        details: Any = None,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint
        self.details = details
        if exit_code is not None:
            self.exit_code = exit_code


class NotFoundError(FcpCliError):
    exit_code = EXIT_NOT_FOUND

    def __init__(self, message: str, *, code: str = "not_found", **kw: Any) -> None:
        super().__init__(message, code=code, **kw)


class ProjectInvalidError(FcpCliError):
    exit_code = EXIT_VALIDATION

    def __init__(self, message: str, *, code: str = "validation_failed", **kw: Any) -> None:
        super().__init__(message, code=code, **kw)


class ToolError(FcpCliError):
    exit_code = EXIT_TOOL

    def __init__(self, message: str, *, code: str = "tool_failed", **kw: Any) -> None:
        super().__init__(message, code=code, **kw)


def suggest(word: str, options: Iterable[str], n: int = 3) -> list[str]:
    """Closest valid names, best first."""
    opts = list(dict.fromkeys(str(o) for o in options))
    w = word.lower()
    close = difflib.get_close_matches(w, opts, n=n, cutoff=0.5)
    contains = [o for o in opts if w and (w in o.lower() or o.lower() in w) and o not in close]
    return (close + contains)[:n]


def describe_error(exc: BaseException) -> tuple[dict[str, Any], int]:
    """Return ``(payload, exit_code)`` for any exception."""
    if isinstance(exc, FcpCliError):
        payload: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.hint:
            payload["hint"] = exc.hint
        if exc.details is not None:
            payload["details"] = exc.details
        return payload, exc.exit_code
    if isinstance(exc, FileNotFoundError):
        path = Path(exc.filename) if isinstance(exc.filename, str) else None
        near = suggest(path.name, [p.name for p in path.parent.iterdir()]) if path and path.name and path.parent.is_dir() else []
        return {
            "code": "file_not_found",
            "message": f"File not found: {path}" if path else str(exc),
            "hint": f"In that folder: {', '.join(near)}" if near else "Check the path. Use absolute paths, and quote paths that contain spaces.",
        }, EXIT_NOT_FOUND
    if isinstance(exc, json.JSONDecodeError):
        return {
            "code": "invalid_json",
            "message": f"Invalid JSON: {exc}",
            "hint": "Pass valid JSON. For long plans, write a file and pass its path.",
        }, EXIT_USAGE
    if isinstance(exc, ET.ParseError):
        return {
            "code": "invalid_xml",
            "message": f"Not a readable FCPXML file: {exc}",
            "hint": "Restore the last good version with: fcp-cli project undo <project>",
        }, EXIT_VALIDATION
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return {"code": "invalid_value", "message": str(exc)}, EXIT_USAGE
    if isinstance(exc, (subprocess.SubprocessError, RuntimeError)):
        return {"code": "tool_failed", "message": str(exc)}, EXIT_TOOL
    return {"code": "internal_error", "message": f"{type(exc).__name__}: {exc}"}, EXIT_INTERNAL

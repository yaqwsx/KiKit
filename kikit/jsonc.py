import json
from typing import IO, Any


def _copyString(text: str, start: int) -> int:
    """Return index just after the double-quoted JSON string starting at start."""
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        i += 1
        if ch == "\\":
            if i < n:
                i += 1
        elif ch == '"':
            break
    return i


def _stripComments(text: str) -> str:
    """Strip //, #, and /* ... */ comments outside JSON strings."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            end = _copyString(text, i)
            out.append(text[i:end])
            i = end
        elif ch == "#" or (ch == "/" and i + 1 < n and text[i + 1] == "/"):
            while i < n and text[i] not in "\r\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                raise json.JSONDecodeError("Unterminated block comment", text, i)
            # Keep token separation and line numbers intact for error reporting.
            newlines = text.count("\n", i, end + 2)
            out.append(" " + "\n" * newlines)
            i = end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _removeTrailingCommas(text: str) -> str:
    """Remove trailing commas before '}' or ']' outside JSON strings."""
    out = []
    i = 0
    n = len(text)
    lastNonWs = ""
    while i < n:
        ch = text[i]
        if ch == '"':
            end = _copyString(text, i)
            out.append(text[i:end])
            lastNonWs = '"'
            i = end
        elif ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if (
                j < n
                and text[j] in "}]"
                and lastNonWs not in ("", "[", "{", ",")
            ):
                i += 1
            else:
                out.append(ch)
                lastNonWs = ch
                i += 1
        else:
            out.append(ch)
            if ch not in " \t\r\n":
                lastNonWs = ch
            i += 1
    return "".join(out)


def loads(text: str) -> Any:
    """Parse JSON with //, #, /* */ comments and trailing commas."""
    return json.loads(_removeTrailingCommas(_stripComments(text)))


def load(fp: IO[str]) -> Any:
    """Parse JSON with comments and trailing commas from a text file object."""
    return loads(fp.read())

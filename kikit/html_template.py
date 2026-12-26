import re
from typing import Any, Dict, List, Optional, Tuple

_HTML_ESCAPE_TABLE = str.maketrans(
    {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#x27;",
        "`": "&#x60;",
    }
)

_PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
_SUPPORTED_BLOCKS = ("if", "unless", "each")
_MISSING = object()


def _escapeHtml(text: str) -> str:
    """Escape HTML special characters matching pybars3 behavior."""
    return text.translate(_HTML_ESCAPE_TABLE)


def _stringify(value: Any) -> str:
    if value is None or value is _MISSING:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _isTruthy(value: Any) -> bool:
    if value is None or value is _MISSING or value is False:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, (str, list, tuple, set)):
        return len(value) > 0
    return True


def _validatePath(expr: str) -> List[str]:
    if not expr or not _PATH_RE.match(expr):
        raise ValueError(f"Unsupported template expression: {expr!r}")
    return expr.split(".")


def _traverse(obj: Any, segments: List[str]) -> Any:
    current = obj
    for seg in segments:
        if isinstance(current, dict) and seg in current:
            current = current[seg]
        else:
            return _MISSING
    return current


def _resolvePath(expr: str, scopes: List[Any]) -> Any:
    segments = _validatePath(expr)
    if segments[0] == "this":
        if not scopes:
            return _MISSING
        return _traverse(scopes[-1], segments[1:])

    head = segments[0]
    for scope in reversed(scopes):
        if isinstance(scope, dict) and head in scope:
            return _traverse(scope, segments)
    return _MISSING


def _tokenize(template: str) -> List[Tuple[str, str]]:
    tokens: List[Tuple[str, str]] = []
    i = 0
    n = len(template)
    while i < n:
        start = template.find("{{", i)
        if start == -1:
            tokens.append(("text", template[i:]))
            break
        if start > i:
            tokens.append(("text", template[i:start]))

        if template.startswith("{{!--", start):
            end = template.find("--}}", start + 5)
            if end == -1:
                raise ValueError(f"Unclosed template comment at offset {start}")
            i = end + 4
        elif template.startswith("{{!", start):
            end = template.find("}}", start + 3)
            if end == -1:
                raise ValueError(f"Unclosed template comment at offset {start}")
            i = end + 2
        elif template.startswith("{{{", start):
            end = template.find("}}}", start + 3)
            if end == -1:
                raise ValueError(f"Unclosed raw template tag at offset {start}")
            expr = template[start + 3 : end].strip()
            _validatePath(expr)
            tokens.append(("raw", expr))
            i = end + 3
        else:
            end = template.find("}}", start + 2)
            if end == -1:
                raise ValueError(f"Unclosed template tag at offset {start}")
            content = template[start + 2 : end].strip()
            if not content:
                raise ValueError(f"Empty template tag at offset {start}")
            tokens.append(("tag", content))
            i = end + 2
    return tokens


def _parseBlock(
    tokens: List[Tuple[str, str]],
    index: int,
    closingName: Optional[str] = None,
) -> Tuple[List[Any], List[Any], int]:
    body: List[Any] = []
    elseBody: List[Any] = []
    target = body
    seenElse = False

    while index < len(tokens):
        kind, value = tokens[index]
        index += 1

        if kind in ("text", "raw"):
            target.append((kind, value))
            continue

        if value.startswith("#"):
            parts = value[1:].split()
            if len(parts) != 2 or parts[0] not in _SUPPORTED_BLOCKS:
                raise ValueError(f"Unsupported template block: {{{{{value}}}}}")
            blockName, expr = parts
            _validatePath(expr)
            subBody, subElse, index = _parseBlock(tokens, index, blockName)
            target.append(("block", blockName, expr, subBody, subElse))
        elif value.startswith("/"):
            name = value[1:].strip()
            if closingName is None or name != closingName:
                raise ValueError(f"Unexpected closing tag {{{{{value}}}}}")
            return body, elseBody, index
        elif value == "else":
            if closingName is None or seenElse:
                raise ValueError("Unexpected {{else}} tag")
            seenElse = True
            target = elseBody
        elif value.startswith("&"):
            expr = value[1:].strip()
            _validatePath(expr)
            target.append(("raw", expr))
        elif value.startswith(">"):
            raise ValueError(f"Unsupported template partial: {{{{{value}}}}}")
        else:
            _validatePath(value)
            target.append(("var", value))

    if closingName is not None:
        raise ValueError(f"Unclosed block {{{{#{closingName}}}}}")
    return body, elseBody, index


def _renderNodes(nodes: List[Any], scopes: List[Any], out: List[str]) -> None:
    for node in nodes:
        kind = node[0]
        if kind == "text":
            out.append(node[1])
        elif kind == "var":
            out.append(_escapeHtml(_stringify(_resolvePath(node[1], scopes))))
        elif kind == "raw":
            out.append(_stringify(_resolvePath(node[1], scopes)))
        elif kind == "block":
            _, blockName, expr, body, elseBody = node
            value = _resolvePath(expr, scopes)
            if blockName == "if":
                _renderNodes(body if _isTruthy(value) else elseBody, scopes, out)
            elif blockName == "unless":
                _renderNodes(elseBody if _isTruthy(value) else body, scopes, out)
            elif blockName == "each":
                if isinstance(value, (list, tuple)) and len(value) > 0:
                    for item in value:
                        scopes.append(item)
                        _renderNodes(body, scopes, out)
                        scopes.pop()
                else:
                    _renderNodes(elseBody, scopes, out)


def renderTemplate(template: str, context: Dict[str, Any]) -> str:
    """
    Render a restricted Handlebars-compatible HTML template without eval/exec.

    Supports {{var}} (HTML-escaped), {{{raw}}} / {{& raw}}, comments
    ({{! ... }} / {{!-- ... --}}), nested {{#if}}/{{#unless}}/{{#each}} blocks
    with optional {{else}}, and safe dict-only dotted/this paths.
    """
    tokens = _tokenize(template)
    nodes, _, _ = _parseBlock(tokens, 0)
    out: List[str] = []
    _renderNodes(nodes, [context], out)
    return "".join(out)

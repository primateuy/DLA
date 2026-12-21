"""Tool registry and tools/list, tools/call handlers.

Tools are plain dicts with a handler callable. Vertical packs (Pro, l10n) can
append to TOOLS without touching the controller. Each handler receives
(env, arguments) and returns a result dict with content and optional
structuredContent. Handlers raise ToolError for execution failures, which we
convert into an isError result so the model can self-correct (MCP two-tier
error model).
"""

import base64
import logging

from .protocol import JsonRpcError, INVALID_PARAMS

_logger = logging.getLogger(__name__)

# Page size for tools/list. Small enough to exercise cursor paging honestly.
_TOOLS_PAGE_SIZE = 50

# Registered tools, populated by tools_core (and later packs) at import time.
TOOLS = []
_BY_NAME = {}


class ToolError(Exception):
    """A tool execution error. Rendered as a tools/call result with isError."""


def register(tool):
    """Register a tool definition dict.

    Required keys: name, description, inputSchema, handler.
    Optional keys: title, outputSchema, annotations.
    """
    if tool["name"] in _BY_NAME:
        # Idempotent under module reload; replace the definition.
        TOOLS[:] = [t for t in TOOLS if t["name"] != tool["name"]]
    TOOLS.append(tool)
    _BY_NAME[tool["name"]] = tool
    return tool


def _public_tool(tool):
    """The client-facing view of a tool (no handler, spec-shaped)."""
    out = {
        "name": tool["name"],
        "description": tool.get("description", ""),
        "inputSchema": tool["inputSchema"],
    }
    if tool.get("title"):
        out["title"] = tool["title"]
    if tool.get("outputSchema"):
        out["outputSchema"] = tool["outputSchema"]
    if tool.get("annotations"):
        out["annotations"] = tool["annotations"]
    if tool.get("execution"):
        out["execution"] = tool["execution"]
    return out


def list_tools(env, cursor=None):
    """tools/list with opaque cursor pagination per the MCP spec."""
    start = 0
    if cursor:
        try:
            start = int(base64.urlsafe_b64decode(cursor.encode()).decode())
        except Exception as exc:  # noqa: BLE001
            raise JsonRpcError(INVALID_PARAMS, "Invalid cursor") from exc
    page = TOOLS[start:start + _TOOLS_PAGE_SIZE]
    result = {"tools": [_public_tool(t) for t in page]}
    if start + _TOOLS_PAGE_SIZE < len(TOOLS):
        nxt = str(start + _TOOLS_PAGE_SIZE).encode()
        result["nextCursor"] = base64.urlsafe_b64encode(nxt).decode()
    return result


def call_tool(env, params):
    """tools/call. Returns {content, structuredContent?, isError}."""
    name = (params or {}).get("name")
    arguments = (params or {}).get("arguments") or {}
    if not name or not isinstance(name, str):
        raise JsonRpcError(INVALID_PARAMS, "Missing tool name")
    tool = _BY_NAME.get(name)
    if tool is None:
        # Unknown tool is a protocol error per spec.
        raise JsonRpcError(INVALID_PARAMS, "Unknown tool: %s" % name)
    if not isinstance(arguments, dict):
        raise JsonRpcError(INVALID_PARAMS, "arguments must be an object")

    try:
        result = tool["handler"](env, arguments)
    except ToolError as exc:
        return _error_result(str(exc))
    except JsonRpcError:
        raise
    except Exception as exc:  # noqa: BLE001 - surface as execution error, sanitized
        _logger.exception("MCP tool %s failed", name)
        return _error_result(_sanitize(str(exc)))

    # Normalize: ensure a content array exists mirroring structured content.
    if "content" not in result:
        result["content"] = [{"type": "text", "text": _as_text(result.get("structuredContent"))}]
    result.setdefault("isError", False)
    return result


def _error_result(message):
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


def _as_text(data):
    import json
    try:
        return json.dumps(data, default=str, ensure_ascii=False, indent=2)
    except Exception:  # pragma: no cover
        return str(data)


def _sanitize(message):
    from .sanitizer import sanitize
    return sanitize(message)

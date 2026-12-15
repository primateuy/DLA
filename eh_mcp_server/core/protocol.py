"""MCP protocol core: JSON-RPC 2.0 dispatch, lifecycle, capability negotiation.

Hand-rolled to the MCP specification revision 2025-11-25. No external MCP SDK
is used at runtime (see docs/EH_MCP_SERVER_BUILD_SPEC.md section 3.3a). This
module is transport-agnostic: it takes a parsed JSON-RPC message plus an Odoo
environment and returns a result dict (or raises JsonRpcError). The controller
owns all HTTP concerns.
"""

import logging

_logger = logging.getLogger(__name__)

# Protocol revisions we can speak, newest first. We echo the client's requested
# version when we support it, otherwise we answer with our latest (LATEST).
#
# 2025-11-25 is the current STABLE revision (verified against
# modelcontextprotocol.io/specification/versioning). The next revision,
# 2026-07-28, is a release candidate (locked 2026-05-21) that makes the protocol
# stateless: it removes the initialize/initialized handshake (SEP-2575) and
# session ids (SEP-2567), and adds the Extensions framework (Tasks, MCP Apps).
# We do NOT advertise it until we honor it. When we add it, gate the stateless
# path on the negotiated version here; our design already leans stateless
# (per-request key auth, save_session=False, DB-backed sessions), so it is an
# additive branch, not a rewrite.
LATEST_PROTOCOL_VERSION = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
# Tracked, not yet honored. Add to SUPPORTED_PROTOCOL_VERSIONS once the stateless
# path and Extensions are implemented and validated with the MCP Inspector.
RC_PROTOCOL_VERSION = "2026-07-28"

SERVER_NAME = "eh-mcp-server"

# RFC 5424 severities, ascending. Used to gate log emission by the session level.
LOG_LEVELS = ("debug", "info", "notice", "warning", "error",
              "critical", "alert", "emergency")


def level_at_least(message_level, set_level):
    """True if message_level should be emitted given the client's set_level."""
    try:
        return LOG_LEVELS.index(message_level) >= LOG_LEVELS.index(set_level)
    except ValueError:
        return True

# JSON-RPC 2.0 error codes plus the MCP-specific ones we use.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32002
URL_ELICITATION_REQUIRED = -32042


class JsonRpcError(Exception):
    """A protocol-level error. Serialized into a JSON-RPC error object.

    Distinct from a tool execution error, which is returned as a normal
    tools/call result with isError=True so the model can self-correct.
    """

    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_dict(self):
        err = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        return err


def negotiate_version(requested):
    """Return the protocolVersion string to answer with."""
    if requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return LATEST_PROTOCOL_VERSION


def server_info(env):
    """serverInfo block for the initialize result."""
    version = "0.0.0"
    try:
        manifest = env["ir.module.module"].sudo().get_module_info("eh_mcp_server")
        version = manifest.get("version") or version
    except Exception:  # pragma: no cover - defensive
        pass
    return {
        "name": SERVER_NAME,
        "title": "ERP Heritage MCP Server",
        "version": version,
        "websiteUrl": "https://erpheritage.com.au",
    }


def server_capabilities(env=None):
    """Advertise exactly what we honor. Pro-tier features (tasks, resource
    subscriptions) are advertised only when the Pro models are installed, so a
    CE-only instance never claims them.
    """
    caps = {
        "tools": {"listChanged": False},
        "resources": {"subscribe": False, "listChanged": False},
        "prompts": {"listChanged": False},
        "completions": {},
        # Honored: log notifications are emitted over the per-request SSE stream
        # when a tools/call client accepts text/event-stream.
        "logging": {},
    }
    if env is not None:
        if "mcp.task" in env:
            caps["tasks"] = {"list": {}, "cancel": {}, "requests": {"tools": {"call": {}}}}
        if "mcp.subscription" in env:
            caps["resources"]["subscribe"] = True
    return caps


def handle_initialize(env, params):
    requested = (params or {}).get("protocolVersion") or LATEST_PROTOCOL_VERSION
    return {
        "protocolVersion": negotiate_version(requested),
        "capabilities": server_capabilities(env),
        "serverInfo": server_info(env),
        "instructions": (
            "Odoo ERP over MCP. Use tools/list to discover tools. Access is "
            "restricted to models an administrator has enabled and to the "
            "permissions of the API key's user."
        ),
    }


def dispatch(env, message, session=None):
    """Dispatch one JSON-RPC request object. Returns a result dict.

    Raises JsonRpcError for protocol-level failures. Notifications (no id) are
    handled by the caller; this function is only called for requests.
    """
    from . import registry, resources, prompts, completion

    method = message.get("method")
    params = message.get("params") or {}

    if method == "initialize":
        return handle_initialize(env, params)
    if method == "ping":
        return {}
    if method == "logging/setLevel":
        level = params.get("level")
        if level not in LOG_LEVELS:
            raise JsonRpcError(INVALID_PARAMS, "Invalid logging level: %s" % level)
        if session:
            session.sudo().write({"log_level": level})
        return {}
    if method == "tools/list":
        return registry.list_tools(env, params.get("cursor"))
    if method == "tools/call":
        # Task augmentation: params.task.ttl turns a call into a durable task
        # (Pro). Otherwise run inline and return the result.
        if params.get("task") and "mcp.task" in env:
            return env["mcp.task"].sudo().create_for_call(env, message, session)
        return registry.call_tool(env, params)
    if method == "resources/list":
        return resources.list_resources(env, params.get("cursor"))
    if method == "resources/templates/list":
        return resources.list_templates(env, params.get("cursor"))
    if method == "resources/read":
        uri = params.get("uri")
        if not uri:
            raise JsonRpcError(INVALID_PARAMS, "Missing resource uri")
        return resources.read(env, uri)
    if method == "resources/subscribe":
        if "mcp.subscription" in env:
            return env["mcp.subscription"].sudo().subscribe(session, params)
        raise JsonRpcError(METHOD_NOT_FOUND, "Subscriptions require MCP Server Pro")
    if method == "resources/unsubscribe":
        if "mcp.subscription" in env:
            return env["mcp.subscription"].sudo().unsubscribe(session, params)
        raise JsonRpcError(METHOD_NOT_FOUND, "Subscriptions require MCP Server Pro")
    if method == "prompts/list":
        return prompts.list_prompts(env, params.get("cursor"))
    if method == "prompts/get":
        return prompts.get_prompt(env, params)
    if method == "completion/complete":
        return completion.complete(env, params)
    if method in ("tasks/get", "tasks/result", "tasks/list", "tasks/cancel"):
        if "mcp.task" not in env:
            raise JsonRpcError(METHOD_NOT_FOUND, "Tasks require MCP Server Pro")
        return env["mcp.task"].sudo().dispatch(method, env, params)

    raise JsonRpcError(METHOD_NOT_FOUND, "Method not found: %s" % method)

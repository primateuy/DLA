"""Native MCP endpoint: /mcp (JSON-RPC 2.0 over Streamable HTTP).

One manual type='http' controller that compiles and runs unchanged on Odoo
16/17/18/19. It owns the transport: Origin validation, protocol-version and
session headers, auth, and JSON-RPC framing. Protocol semantics live in
core/protocol.py. No external MCP SDK is used.
"""

import json
import logging
import time
from urllib.parse import urlparse

from odoo import http
from odoo.http import request

from ..core import protocol, permissions, ratelimit
from ..core.protocol import JsonRpcError

_logger = logging.getLogger(__name__)

_JSON = [("Content-Type", "application/json")]


def _client_ip():
    try:
        return request.httprequest.remote_addr
    except Exception:
        return None


class EhMcpController(http.Controller):

    # -- helpers ------------------------------------------------------------

    def _allowed_hosts(self):
        raw = (
            request.env["ir.config_parameter"].sudo().get_param("eh_mcp.allowed_hosts", "")
        )
        hosts = {h.strip() for h in (raw or "").split(",") if h.strip()}
        req_host = (request.httprequest.host or "").split(":")[0]
        hosts.update({req_host, "localhost", "127.0.0.1"})
        return hosts

    def _origin_ok(self):
        """Reject cross-origin browser requests (DNS-rebind protection)."""
        origin = request.httprequest.headers.get("Origin")
        if not origin:
            return True  # non-browser client, no Origin to validate
        host = urlparse(origin).hostname
        return host in self._allowed_hosts()

    def _bearer(self):
        auth = request.httprequest.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return request.httprequest.headers.get("X-API-Key")

    def _authenticate(self):
        key = self._bearer()
        if not key:
            return False
        # 1. Dedicated MCP API key.
        uid = request.env["res.users.apikeys"]._mcp_check(key)
        if uid:
            return uid
        # 2. OAuth 2.1 bearer token, if the Pro resource server is installed.
        #    Seam: Pro provides mcp.oauth with _verify (JWT + audience check).
        if "mcp.oauth" in request.env:
            resource = "%s/mcp" % request.httprequest.url_root.rstrip("/")
            try:
                return request.env["mcp.oauth"].sudo()._verify(key, resource)
            except Exception:  # noqa: BLE001 - a broken token must 401, not 500
                _logger.exception("MCP OAuth verification error")
                return False
        return False

    def _prm_url(self):
        base = request.httprequest.url_root.rstrip("/")
        return "%s/.well-known/oauth-protected-resource" % base

    def _http_error(self, status, message, www_auth=False):
        headers = list(_JSON)
        if www_auth:
            headers.append((
                "WWW-Authenticate",
                'Bearer resource_metadata="%s"' % self._prm_url(),
            ))
        body = json.dumps({"error": message})
        return request.make_response(body, headers=headers, status=status)

    def _rpc_error(self, msg_id, code, message, data=None, status=200):
        payload = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": code, "message": message},
        }
        if data is not None:
            payload["error"]["data"] = data
        return request.make_response(json.dumps(payload), headers=list(_JSON), status=status)

    def _wants_sse(self):
        return "text/event-stream" in (request.httprequest.headers.get("Accept") or "")

    @staticmethod
    def _sse(event, obj, event_id):
        return "id: %d\nevent: %s\ndata: %s\n\n" % (
            event_id, event, json.dumps(obj, default=str))

    def _sse_tools_call(self, env, message, session, uid, pv):
        """Answer a tools/call over a bounded per-request SSE stream.

        The tool runs and the audit is written EAGERLY (while the request cursor
        is open); only the pre-serialized SSE event strings are streamed. This
        avoids doing DB work inside the response generator, which the WSGI layer
        consumes after the request transaction may have been committed. The
        stream carries notifications/message (logging, gated by the session
        level), notifications/progress (when a progressToken is supplied), and
        the JSON-RPC response as the final event. Falls back to single JSON when
        the client does not accept event-stream.
        """
        params = message.get("params") or {}
        msg_id = message.get("id")
        name = params.get("name")
        model = (params.get("arguments") or {}).get("model")
        progress_token = (params.get("_meta") or {}).get("progressToken")
        set_level = (session.log_level if session else None) or "info"

        started = time.time()
        try:
            result = protocol.dispatch(env, message, session=session)
            payload = {"jsonrpc": "2.0", "id": msg_id, "result": result}
        except JsonRpcError as exc:
            payload = {"jsonrpc": "2.0", "id": msg_id, "error": exc.to_dict()}
        except Exception as exc:  # noqa: BLE001
            _logger.exception("MCP SSE dispatch error")
            from ..core.sanitizer import sanitize
            payload = {"jsonrpc": "2.0", "id": msg_id,
                       "error": {"code": protocol.INTERNAL_ERROR, "message": sanitize(str(exc))}}
        dur = int((time.time() - started) * 1000)

        env["mcp.log"].sudo().log_event(
            "tool_call", user_id=uid, endpoint="/mcp", ip_address=_client_ip(),
            tool_name=name, model_name=model, duration_ms=dur,
            session_id=session.session_id if session else None,
        )

        events = ["id: 0\nevent: ping\ndata: {}\n\n"]
        eid = 0
        if protocol.level_at_least("info", set_level):
            eid += 1
            events.append(self._sse("message", {
                "jsonrpc": "2.0", "method": "notifications/message",
                "params": {"level": "info", "logger": "eh_mcp",
                           "data": "tool %s finished in %dms" % (name, dur)},
            }, eid))
        if progress_token:
            eid += 1
            events.append(self._sse("message", {
                "jsonrpc": "2.0", "method": "notifications/progress",
                "params": {"progressToken": progress_token, "progress": 1, "total": 1},
            }, eid))
        eid += 1
        events.append(self._sse("message", payload, eid))

        # Events are computed upfront, so we return a buffered event-stream body
        # (with Content-Length) rather than a chunked stream. The client parses
        # identical SSE events; live chunked streaming for long-running work is
        # the gevent-backed tasks increment.
        headers = [
            ("Content-Type", "text/event-stream"),
            ("Cache-Control", "no-cache"),
            ("X-Accel-Buffering", "no"),
            ("MCP-Protocol-Version", pv or protocol.LATEST_PROTOCOL_VERSION),
        ]
        return request.make_response("".join(events), headers=headers, status=200)

    def _handle_get_stream(self):
        """GET: deliver queued server-to-client notifications (subscriptions).

        Bounded long-poll: returns whatever is queued for the session right now
        as an event stream, then closes; the client re-opens to keep receiving.
        Requires the Pro subscription layer; otherwise 405.
        """
        uid = self._authenticate()
        if not uid:
            return self._http_error(401, "Authentication required.", www_auth=True)
        env = request.env(user=uid)
        # Same gates as the POST path: the notification drain is neither exempt
        # from the master switch nor unthrottled by the rate limiter.
        if not permissions.is_mcp_enabled(env):
            return self._http_error(503, "MCP Server is disabled on this instance.")
        if "mcp.subscription" not in env:
            return self._http_error(405, "Streaming requires MCP Server Pro.")
        allowed, retry_after = ratelimit.check(env, uid)
        if not allowed:
            env["mcp.log"].sudo().log_event(
                "rate_limit", user_id=uid, endpoint="/mcp", ip_address=_client_ip(),
                error_message="Rate limit exceeded",
            )
            headers = list(_JSON) + [("Retry-After", str(retry_after))]
            return request.make_response(
                json.dumps({"error": "Rate limit exceeded"}), headers=headers, status=429)
        sid = request.httprequest.headers.get("Mcp-Session-Id")
        session = env["mcp.session"].resolve(sid) if sid else env["mcp.session"].browse()
        # Only the owning user may drain a session's notification queue.
        if sid and (not session or session.user_id.id != uid):
            return self._http_error(404, "Unknown or expired MCP session.")
        # Keep the session alive while the client actively drains, so a long-poll
        # consumer does not idle-expire mid-use.
        if session:
            session.touch()
        events = ["id: 0\nevent: ping\ndata: {}\n\n"]
        drain_id = session.session_id if session else None
        for i, note in enumerate(env["mcp.notification"].sudo().drain(drain_id), start=1):
            events.append(self._sse("message", note, i))
        headers = [
            ("Content-Type", "text/event-stream"),
            ("Cache-Control", "no-cache"),
            ("X-Accel-Buffering", "no"),
        ]
        return request.make_response("".join(events), headers=headers, status=200)

    # -- endpoint -----------------------------------------------------------

    @http.route("/mcp", type="http", auth="public", methods=["POST", "GET", "OPTIONS"],
                csrf=False, save_session=False)
    def mcp(self, **kw):
        httpreq = request.httprequest

        if httpreq.method == "OPTIONS":
            return request.make_response("", headers=list(_JSON), status=204)

        if not self._origin_ok():
            return self._http_error(403, "Origin not allowed.")

        if httpreq.method == "GET":
            return self._handle_get_stream()

        pv = httpreq.headers.get("MCP-Protocol-Version")
        if pv and pv not in protocol.SUPPORTED_PROTOCOL_VERSIONS:
            return self._http_error(400, "Unsupported MCP-Protocol-Version: %s" % pv)

        raw = httpreq.get_data(as_text=True) or ""
        try:
            message = json.loads(raw) if raw else {}
        except ValueError:
            return self._rpc_error(None, protocol.PARSE_ERROR, "Parse error")

        if isinstance(message, list):
            return self._rpc_error(None, protocol.INVALID_REQUEST,
                                   "JSON-RPC batching is not supported")
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not message.get("method"):
            return self._rpc_error(message.get("id") if isinstance(message, dict) else None,
                                   protocol.INVALID_REQUEST, "Invalid JSON-RPC request")

        method = message.get("method")
        msg_id = message.get("id")
        is_notification = "id" not in message

        uid = self._authenticate()
        if not uid:
            request.env["mcp.log"].sudo().log_event(
                "auth_failure", endpoint="/mcp", ip_address=_client_ip(),
                error_message="Missing or invalid API key",
            )
            return self._http_error(401, "Authentication required. Provide an MCP API key.",
                                    www_auth=True)

        env = request.env(user=uid)

        if not permissions.is_mcp_enabled(env) and method != "ping":
            return self._http_error(503, "MCP Server is disabled on this instance.")

        # Rate limiting: DB-backed, correct across workers (unlike a per-worker dict).
        allowed, retry_after = ratelimit.check(env, uid)
        if not allowed:
            env["mcp.log"].sudo().log_event(
                "rate_limit", user_id=uid, endpoint="/mcp", ip_address=_client_ip(),
                error_message="Rate limit exceeded",
            )
            headers = list(_JSON) + [("Retry-After", str(retry_after))]
            body = json.dumps({
                "jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32000, "message": "Rate limit exceeded",
                          "data": {"retryAfter": retry_after}},
            })
            return request.make_response(body, headers=headers, status=429)

        # Session validation (issued on initialize; validated when presented).
        sid_header = httpreq.headers.get("Mcp-Session-Id")
        session = env["mcp.session"].browse()
        if sid_header:
            session = env["mcp.session"].resolve(sid_header)
            # Bind the session to the authenticated user: a caller must not be
            # able to touch, reconfigure, or read another user's session.
            if not session or session.user_id.id != uid:
                return self._http_error(404, "Unknown or expired MCP session.")
            session.touch()
            # Expose the session id so tool handlers can consult client
            # capabilities (e.g. elicitation) without a signature change.
            env = env(context=dict(env.context, mcp_session_id=sid_header))

        if is_notification:
            # notifications/initialized and friends: acknowledge, no body.
            return request.make_response("", headers=list(_JSON), status=202)

        # Streamable HTTP: if the client accepts an event stream, answer a
        # tools/call over a bounded per-request SSE stream carrying log and
        # progress notifications plus the final response. Fallback below is a
        # single JSON response when the client does not accept event-stream.
        if method == "tools/call" and self._wants_sse():
            return self._sse_tools_call(env, message, session, uid, pv)

        started = time.time()
        try:
            result = protocol.dispatch(env, message, session=session)
        except JsonRpcError as exc:
            return self._rpc_error(msg_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # noqa: BLE001
            _logger.exception("MCP dispatch error")
            from ..core.sanitizer import sanitize
            env["mcp.log"].sudo().log_event(
                "error", user_id=uid, endpoint="/mcp", ip_address=_client_ip(),
                error_code="E500", error_message=sanitize(str(exc)),
            )
            return self._rpc_error(msg_id, protocol.INTERNAL_ERROR, "Internal error")

        headers = list(_JSON)
        if method == "initialize":
            negotiated = result.get("protocolVersion", protocol.LATEST_PROTOCOL_VERSION)
            init_params = message.get("params") or {}
            sid = env["mcp.session"].new_session(
                uid, negotiated, init_params.get("clientInfo"),
                capabilities=init_params.get("capabilities"),
            )
            headers.append(("Mcp-Session-Id", sid))
            headers.append(("MCP-Protocol-Version", negotiated))
            env["mcp.log"].sudo().log_event(
                "auth_success", user_id=uid, endpoint="/mcp", ip_address=_client_ip(),
                session_id=sid, protocol_version=negotiated,
            )
        else:
            headers.append(("MCP-Protocol-Version", pv or protocol.LATEST_PROTOCOL_VERSION))

        if method == "tools/call":
            params = message.get("params") or {}
            env["mcp.log"].sudo().log_event(
                "tool_call", user_id=uid, endpoint="/mcp", ip_address=_client_ip(),
                tool_name=params.get("name"),
                model_name=(params.get("arguments") or {}).get("model"),
                duration_ms=int((time.time() - started) * 1000),
                session_id=sid_header,
            )

        payload = {"jsonrpc": "2.0", "id": msg_id, "result": result}
        return request.make_response(json.dumps(payload, default=str), headers=headers, status=200)

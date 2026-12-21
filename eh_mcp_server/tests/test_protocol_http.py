import json
from datetime import datetime, timedelta

from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestMcpProtocolHttp(HttpCase):

    def setUp(self):
        super().setUp()
        params = self.env["ir.config_parameter"].sudo()
        params.set_param("eh_mcp.enabled", "True")
        partner_model = self.env["ir.model"].sudo().search(
            [("model", "=", "res.partner")], limit=1
        )
        self.env["mcp.enabled.model"].create({
            "model_id": partner_model.id,
            "allow_read": True, "allow_create": True,
            "allow_write": True, "allow_unlink": True,
        })
        currency_model = self.env["ir.model"].sudo().search(
            [("model", "=", "res.currency")], limit=1
        )
        self.env["mcp.enabled.model"].create({
            "model_id": currency_model.id, "allow_read": True,
        })
        # res.users.groups_id was renamed to group_ids in Odoo 19.
        # partner_manager so Odoo's own ACL permits partner CRUD (our layer
        # respects Odoo ACLs, so the key user must actually hold the rights).
        groups = [
            self.env.ref("eh_mcp_server.group_mcp_user").id,
            self.env.ref("base.group_partner_manager").id,
        ]
        group_field = "group_ids" if "group_ids" in self.env["res.users"]._fields else "groups_id"
        self.user = self.env["res.users"].create({
            "name": "MCP Tester",
            "login": "mcp_tester",
            group_field: [(6, 0, groups)],
        })
        exp = datetime.now() + timedelta(days=30)
        self.key = self.env["res.users.apikeys"].with_user(self.user)._mcp_generate("test key", exp)

    def _rpc(self, method, params=None, msg_id=1, key=None, extra_headers=None, notification=False):
        payload = {"jsonrpc": "2.0", "method": method}
        if not notification:
            payload["id"] = msg_id
        if params is not None:
            payload["params"] = params
        headers = {"Content-Type": "application/json"}
        if key is None:
            key = self.key
        if key:
            headers["Authorization"] = "Bearer %s" % key
        if extra_headers:
            headers.update(extra_headers)
        return self.url_open("/mcp", data=json.dumps(payload), headers=headers, timeout=30)

    def test_initialize(self):
        r = self._rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                     "clientInfo": {"name": "pytest", "version": "1.0"}})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["jsonrpc"], "2.0")
        result = body["result"]
        self.assertEqual(result["protocolVersion"], "2025-11-25")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(result["serverInfo"]["name"], "eh-mcp-server")
        self.assertTrue(r.headers.get("Mcp-Session-Id"))

    def test_auth_required(self):
        r = self._rpc("initialize", {"protocolVersion": "2025-11-25"}, key="")
        self.assertEqual(r.status_code, 401)
        self.assertIn("resource_metadata", r.headers.get("WWW-Authenticate", ""))

    def test_ping(self):
        r = self._rpc("ping")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["result"], {})

    def test_tools_list(self):
        r = self._rpc("tools/list")
        self.assertEqual(r.status_code, 200)
        tools = r.json()["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertLessEqual(
            {"who_am_i", "list_models", "search_records", "get_record"}, names
        )
        for tool in tools:
            self.assertIn("inputSchema", tool)
            self.assertIsInstance(tool["inputSchema"], dict)

    def test_tools_call_search(self):
        r = self._rpc("tools/call", {"name": "search_records",
                                     "arguments": {"model": "res.partner", "limit": 2}})
        self.assertEqual(r.status_code, 200)
        result = r.json()["result"]
        self.assertFalse(result.get("isError"))
        self.assertIn("structuredContent", result)
        self.assertIn("records", result["structuredContent"])

    def test_tools_call_who_am_i(self):
        r = self._rpc("tools/call", {"name": "who_am_i", "arguments": {}})
        result = r.json()["result"]
        self.assertFalse(result.get("isError"))
        self.assertEqual(result["structuredContent"]["login"], "mcp_tester")

    def test_permission_denied_is_execution_error(self):
        r = self._rpc("tools/call", {"name": "search_records",
                                     "arguments": {"model": "res.country"}})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["result"].get("isError"))

    def test_unknown_method(self):
        r = self._rpc("foo/bar")
        body = r.json()
        self.assertIn("error", body)
        self.assertEqual(body["error"]["code"], -32601)

    def test_unknown_tool_is_protocol_error(self):
        r = self._rpc("tools/call", {"name": "does_not_exist", "arguments": {}})
        body = r.json()
        self.assertIn("error", body)
        self.assertEqual(body["error"]["code"], -32602)

    def test_origin_rejected(self):
        r = self._rpc("initialize", {"protocolVersion": "2025-11-25"},
                      extra_headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_bad_protocol_version_header(self):
        r = self._rpc("ping", extra_headers={"MCP-Protocol-Version": "1999-01-01"})
        self.assertEqual(r.status_code, 400)

    def test_notification_returns_202(self):
        r = self._rpc("notifications/initialized", notification=True)
        self.assertEqual(r.status_code, 202)

    def test_batch_rejected(self):
        headers = {"Content-Type": "application/json", "Authorization": "Bearer %s" % self.key}
        r = self.url_open("/mcp", data=json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "ping"}]),
                          headers=headers, timeout=30)
        self.assertEqual(r.json()["error"]["code"], -32600)

    def test_well_known_prm(self):
        r = self.url_open("/.well-known/oauth-protected-resource", timeout=30)
        self.assertEqual(r.status_code, 200)
        self.assertIn("scopes_supported", r.json())

    def test_create_update_delete_over_http(self):
        r = self._rpc("tools/call", {"name": "create_record",
                                     "arguments": {"model": "res.partner",
                                                   "values": {"name": "MCP HTTP Co"}}})
        result = r.json()["result"]
        self.assertFalse(result.get("isError"))
        pid = result["structuredContent"]["id"]

        r = self._rpc("tools/call", {"name": "update_record",
                                     "arguments": {"model": "res.partner", "record_id": pid,
                                                   "values": {"phone": "555"}}})
        self.assertFalse(r.json()["result"].get("isError"))

        r = self._rpc("tools/call", {"name": "delete_record",
                                     "arguments": {"model": "res.partner", "record_id": pid}})
        self.assertFalse(r.json()["result"].get("isError"))

    def test_create_denied_on_readonly_model(self):
        r = self._rpc("tools/call", {"name": "create_record",
                                     "arguments": {"model": "res.currency",
                                                   "values": {"name": "ZZ9", "symbol": "Z"}}})
        self.assertTrue(r.json()["result"].get("isError"))

    def test_batch_write_over_http(self):
        r = self._rpc("tools/call", {"name": "batch_write",
                                     "arguments": {"model": "res.partner", "operation": "create",
                                                   "items": [{"name": "H1"}, {"name": "H2"}]}})
        result = r.json()["result"]
        self.assertFalse(result.get("isError"))
        self.assertEqual(result["structuredContent"]["count"], 2)

    def test_rate_limit_429(self):
        self.env["ir.config_parameter"].sudo().set_param("eh_mcp.rate_limit", "2")
        self.assertEqual(self._rpc("ping").status_code, 200)
        self.assertEqual(self._rpc("ping").status_code, 200)
        r = self._rpc("ping")
        self.assertEqual(r.status_code, 429)
        self.assertTrue(r.headers.get("Retry-After"))

    def test_cancelled_notification(self):
        r = self._rpc("notifications/cancelled", {"requestId": 1}, notification=True)
        self.assertEqual(r.status_code, 202)

    def test_tools_list_bad_cursor(self):
        r = self._rpc("tools/list", {"cursor": "not-valid"})
        body = r.json()
        self.assertIn("error", body)
        self.assertEqual(body["error"]["code"], -32602)

    def test_initialize_advertises_phase2_capabilities(self):
        r = self._rpc("initialize", {"protocolVersion": "2025-11-25"})
        caps = r.json()["result"]["capabilities"]
        for cap in ("tools", "resources", "prompts", "completions", "logging"):
            self.assertIn(cap, caps)

    def test_resources_templates_list_http(self):
        r = self._rpc("resources/templates/list")
        tmpls = r.json()["result"]["resourceTemplates"]
        self.assertTrue(any("{?" in t["uriTemplate"] for t in tmpls))

    def test_resources_read_http(self):
        p = self.env["res.partner"].create({"name": "HTTP Res"})
        r = self._rpc("resources/read", {"uri": "odoo://res.partner/record/%s" % p.id})
        contents = r.json()["result"]["contents"]
        self.assertTrue(contents)

    def test_resources_search_query_params_http(self):
        self.env["res.partner"].create({"name": "QP Target"})
        uri = 'odoo://res.partner/search?domain=[["name","=","QP Target"]]&fields=name&limit=5'
        r = self._rpc("resources/read", {"uri": uri})
        import json as _json
        jc = [c for c in r.json()["result"]["contents"] if c["mimeType"] == "application/json"][0]
        self.assertGreaterEqual(_json.loads(jc["text"])["total"], 1)

    def test_prompts_list_and_get_http(self):
        r = self._rpc("prompts/list")
        names = {p["name"] for p in r.json()["result"]["prompts"]}
        self.assertIn("summarize_record", names)
        r = self._rpc("prompts/get", {"name": "summarize_record",
                                      "arguments": {"model": "res.partner", "record_id": "1"}})
        self.assertTrue(r.json()["result"]["messages"])

    def test_completion_http(self):
        r = self._rpc("completion/complete", {
            "ref": {"type": "ref/prompt", "name": "summarize_record"},
            "argument": {"name": "model", "value": "res.par"},
        })
        self.assertIn("res.partner", r.json()["result"]["completion"]["values"])

    def test_logging_set_level_http(self):
        r = self._rpc("logging/setLevel", {"level": "info"})
        self.assertEqual(r.json()["result"], {})
        r = self._rpc("logging/setLevel", {"level": "bogus"})
        self.assertEqual(r.json()["error"]["code"], -32602)

    def test_tools_call_sse_stream(self):
        # When the client accepts an event stream, the response is SSE carrying
        # log + progress notifications and the final response.
        r = self._rpc(
            "tools/call",
            {"name": "who_am_i", "arguments": {}, "_meta": {"progressToken": "p1"}},
            extra_headers={"Accept": "application/json, text/event-stream"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/event-stream", r.headers.get("Content-Type", ""))
        body = r.text
        self.assertIn("notifications/message", body)   # log notification
        self.assertIn("notifications/progress", body)   # progress notification
        self.assertIn('"result"', body)                 # final response event

    def test_tools_call_json_fallback_without_sse(self):
        # No event-stream in Accept -> single JSON response (fallback).
        r = self._rpc("tools/call", {"name": "who_am_i", "arguments": {}})
        self.assertIn("application/json", r.headers.get("Content-Type", ""))
        self.assertFalse(r.json()["result"].get("isError"))

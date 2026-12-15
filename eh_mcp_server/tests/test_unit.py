from odoo.tests import TransactionCase, tagged

from odoo.addons.eh_mcp_server.core import protocol, registry, permissions


@tagged("post_install", "-at_install")
class TestMcpUnit(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param("eh_mcp.enabled", "True")
        self.partner_model = self.env["ir.model"].sudo().search(
            [("model", "=", "res.partner")], limit=1
        )
        self.enabled = self.env["mcp.enabled.model"].create({
            "model_id": self.partner_model.id,
            "allow_read": True,
        })

    def test_version_negotiation(self):
        self.assertEqual(protocol.negotiate_version("2025-11-25"), "2025-11-25")
        self.assertEqual(protocol.negotiate_version("2024-11-05"), "2024-11-05")
        # Unknown falls back to our latest.
        self.assertEqual(protocol.negotiate_version("1999-01-01"), protocol.LATEST_PROTOCOL_VERSION)

    def test_capabilities_declares_only_honored(self):
        caps = protocol.server_capabilities()
        self.assertIn("tools", caps)
        self.assertIn("resources", caps)
        self.assertIn("prompts", caps)
        self.assertIn("completions", caps)
        # logging is honored: emitted over the per-request SSE stream.
        self.assertIn("logging", caps)
        # Resource subscriptions are Pro tier; not advertised in CE.
        self.assertFalse(caps["resources"]["subscribe"])

    def test_registry_has_core_tools(self):
        names = {t["name"] for t in registry.TOOLS}
        self.assertLessEqual(
            {"who_am_i", "list_models", "search_records", "get_record"}, names
        )
        for tool in registry.TOOLS:
            self.assertIsInstance(tool["inputSchema"], dict)
            self.assertIn("annotations", tool)

    def test_permission_gate(self):
        self.assertTrue(permissions.check_operation(self.env, "res.partner", "read"))
        self.assertFalse(permissions.check_operation(self.env, "res.partner", "unlink"))
        self.assertFalse(permissions.check_operation(self.env, "res.country", "read"))

    def test_require_raises_on_denied(self):
        from odoo.addons.eh_mcp_server.core.registry import ToolError
        with self.assertRaises(ToolError):
            permissions.require(self.env, "res.country", "read")

    def test_unique_model_constraint(self):
        # A duplicate is blocked either by the DB unique index (race-safe) or the
        # friendly Python constraint, depending on flush order.
        from odoo.exceptions import ValidationError
        from odoo.tools import mute_logger
        from psycopg2 import IntegrityError
        raised = False
        with mute_logger("odoo.sql_db"):
            try:
                with self.env.cr.savepoint():
                    self.env["mcp.enabled.model"].create({
                        "model_id": self.partner_model.id,
                        "allow_read": True,
                    })
                    self.env.flush_all()
            except (ValidationError, IntegrityError):
                raised = True
        self.assertTrue(raised)

    def test_tool_call_search_returns_structured(self):
        res = registry.call_tool(self.env, {
            "name": "search_records",
            "arguments": {"model": "res.partner", "limit": 3},
        })
        self.assertFalse(res.get("isError"))
        self.assertIn("structuredContent", res)
        self.assertIn("records", res["structuredContent"])

    def test_tool_call_denied_is_iserror(self):
        res = registry.call_tool(self.env, {
            "name": "search_records",
            "arguments": {"model": "res.country"},
        })
        self.assertTrue(res.get("isError"))

    def test_session_roundtrip(self):
        sid = self.env["mcp.session"].new_session(self.env.uid, "2025-11-25", {"name": "test"})
        self.assertTrue(sid)
        sess = self.env["mcp.session"].resolve(sid)
        self.assertTrue(sess)
        self.assertEqual(sess.user_id.id, self.env.uid)
        self.assertFalse(self.env["mcp.session"].resolve("bogus"))

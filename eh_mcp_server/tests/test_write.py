from odoo.tests import TransactionCase, tagged

from odoo.addons.eh_mcp_server.core import registry, ratelimit


@tagged("post_install", "-at_install")
class TestMcpWrite(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param("eh_mcp.enabled", "True")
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

    def _call(self, name, arguments):
        return registry.call_tool(self.env, {"name": name, "arguments": arguments})

    def test_create_update_delete(self):
        res = self._call("create_record", {"model": "res.partner", "values": {"name": "MCP Co"}})
        self.assertFalse(res.get("isError"))
        pid = res["structuredContent"]["id"]
        self.assertTrue(res["structuredContent"]["url"])

        res = self._call("update_record", {"model": "res.partner", "record_id": pid,
                                           "values": {"phone": "123"}})
        self.assertFalse(res.get("isError"))
        self.assertEqual(self.env["res.partner"].browse(pid).phone, "123")

        res = self._call("delete_record", {"model": "res.partner", "record_id": pid})
        self.assertFalse(res.get("isError"))
        self.assertFalse(self.env["res.partner"].browse(pid).exists())

    def test_create_denied_when_not_permitted(self):
        res = self._call("create_record", {"model": "res.currency",
                                           "values": {"name": "ZZZ", "symbol": "Z"}})
        self.assertTrue(res.get("isError"))

    def test_create_empty_values_is_error(self):
        res = self._call("create_record", {"model": "res.partner", "values": {}})
        self.assertTrue(res.get("isError"))

    def test_batch_create(self):
        res = self._call("batch_write", {"model": "res.partner", "operation": "create",
                                         "items": [{"name": "B1"}, {"name": "B2"}, {"name": "B3"}]})
        self.assertFalse(res.get("isError"))
        self.assertEqual(res["structuredContent"]["count"], 3)

    def test_batch_all_or_nothing(self):
        # A bad item must roll the whole batch back: none of the good ones persist.
        res = self._call("batch_write", {"model": "res.partner", "operation": "create",
                                         "items": [{"name": "Keeper-XYZ"}, {}]})
        self.assertTrue(res.get("isError"))
        self.assertFalse(self.env["res.partner"].search([("name", "=", "Keeper-XYZ")]))

    def test_batch_size_cap(self):
        self.env["ir.config_parameter"].sudo().set_param("eh_mcp.batch_max", "2")
        res = self._call("batch_write", {"model": "res.partner", "operation": "create",
                                         "items": [{"name": "a"}, {"name": "b"}, {"name": "c"}]})
        self.assertTrue(res.get("isError"))

    def test_describe_model(self):
        res = self._call("describe_model", {"model": "res.partner"})
        self.assertFalse(res.get("isError"))
        self.assertGreater(res["structuredContent"]["count"], 0)
        names = {f["name"] for f in res["structuredContent"]["fields"]}
        self.assertIn("name", names)

    def test_aggregate_records(self):
        res = self._call("aggregate_records", {"model": "res.partner", "groupby": ["is_company"]})
        self.assertFalse(res.get("isError"))
        self.assertIn("groups", res["structuredContent"])

    def test_post_message(self):
        partner = self.env["res.partner"].create({"name": "Chatter Target"})
        res = self._call("post_message", {"model": "res.partner", "record_id": partner.id,
                                          "body": "Hello from MCP"})
        self.assertFalse(res.get("isError"))
        self.assertTrue(res["structuredContent"]["message_id"])

    def test_rate_limit_logic(self):
        self.env["ir.config_parameter"].sudo().set_param("eh_mcp.rate_limit", "2")
        self.assertEqual(ratelimit.check(self.env, self.env.uid)[0], True)
        self.assertEqual(ratelimit.check(self.env, self.env.uid)[0], True)
        allowed, retry = ratelimit.check(self.env, self.env.uid)
        self.assertFalse(allowed)
        self.assertGreater(retry, 0)

    def test_rate_limit_unlimited(self):
        self.env["ir.config_parameter"].sudo().set_param("eh_mcp.rate_limit", "0")
        for _i in range(5):
            self.assertTrue(ratelimit.check(self.env, self.env.uid)[0])

    def test_tools_list_pagination_shape(self):
        page = registry.list_tools(self.env)
        self.assertIn("tools", page)
        # All Phase 1 tools fit in one page, so no cursor is emitted.
        self.assertNotIn("nextCursor", page)

    def test_tools_list_bad_cursor(self):
        from odoo.addons.eh_mcp_server.core.protocol import JsonRpcError
        with self.assertRaises(JsonRpcError):
            registry.list_tools(self.env, cursor="not-valid")

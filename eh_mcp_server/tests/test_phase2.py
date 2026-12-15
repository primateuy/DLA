from odoo.tests import TransactionCase, tagged

from odoo.addons.eh_mcp_server.core import (
    resources, prompts, completion, sanitizer, formatters,
)
from odoo.addons.eh_mcp_server.core.tools_analytics import normalize_read_group
from odoo.addons.eh_mcp_server.core.protocol import JsonRpcError


@tagged("post_install", "-at_install")
class TestMcpPhase2(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param("eh_mcp.enabled", "True")
        partner_model = self.env["ir.model"].sudo().search([("model", "=", "res.partner")], limit=1)
        self.env["mcp.enabled.model"].create({
            "model_id": partner_model.id, "allow_read": True,
        })
        self.partner = self.env["res.partner"].create({"name": "Res Target", "phone": "1"})

    # -- resources ----------------------------------------------------------

    def test_resource_read_record(self):
        res = resources.read(self.env, "odoo://res.partner/record/%s" % self.partner.id)
        self.assertTrue(res["contents"])
        mimetypes = {c["mimeType"] for c in res["contents"]}
        self.assertIn("text/plain", mimetypes)
        self.assertIn("application/json", mimetypes)

    def test_resource_read_fields(self):
        res = resources.read(self.env, "odoo://res.partner/fields")
        self.assertIn("application/json", {c["mimeType"] for c in res["contents"]})

    def test_resource_count_with_domain(self):
        uri = 'odoo://res.partner/count?domain=[["name","=","Res Target"]]'
        res = resources.read(self.env, uri)
        import json
        payload = json.loads(res["contents"][0]["text"])
        self.assertGreaterEqual(payload["count"], 1)

    def test_resource_search_with_query_params(self):
        uri = 'odoo://res.partner/search?domain=[["name","=","Res Target"]]&fields=name,phone&limit=5'
        res = resources.read(self.env, uri)
        import json
        payload = json.loads([c for c in res["contents"] if c["mimeType"] == "application/json"][0]["text"])
        self.assertGreaterEqual(payload["total"], 1)
        self.assertTrue(all("name" in r for r in payload["records"]))

    def test_resource_read_denied_model(self):
        with self.assertRaises(JsonRpcError):
            resources.read(self.env, "odoo://res.country/record/1")

    def test_resource_templates_have_query_params(self):
        tmpls = resources.list_templates(self.env)["resourceTemplates"]
        search = [t for t in tmpls if t["name"] == "Search"][0]
        self.assertIn("{?", search["uriTemplate"])  # RFC 6570 query expansion

    def test_resource_list(self):
        res = resources.list_resources(self.env)
        uris = {r["uri"] for r in res["resources"]}
        self.assertIn("odoo://res.partner/fields", uris)

    # -- prompts ------------------------------------------------------------

    def test_prompts_list(self):
        names = {p["name"] for p in prompts.list_prompts(self.env)["prompts"]}
        self.assertLessEqual({"summarize_record", "draft_followup", "explain_records"}, names)

    def test_prompt_get_renders(self):
        res = prompts.get_prompt(self.env, {"name": "summarize_record",
                                            "arguments": {"model": "res.partner", "record_id": "5"}})
        self.assertEqual(res["messages"][0]["role"], "user")
        self.assertIn("res.partner", res["messages"][0]["content"]["text"])

    def test_prompt_missing_required_arg(self):
        with self.assertRaises(JsonRpcError):
            prompts.get_prompt(self.env, {"name": "summarize_record", "arguments": {}})

    # -- completion ---------------------------------------------------------

    def test_completion_model(self):
        res = completion.complete(self.env, {
            "ref": {"type": "ref/prompt", "name": "summarize_record"},
            "argument": {"name": "model", "value": "res.par"},
        })
        self.assertIn("res.partner", res["completion"]["values"])

    def test_completion_bad_ref(self):
        with self.assertRaises(JsonRpcError):
            completion.complete(self.env, {"ref": {"type": "ref/bogus"}, "argument": {}})

    # -- sanitizer ----------------------------------------------------------

    def test_sanitizer_strips_internals(self):
        raw = ('Traceback (most recent call last):\n'
               '  File "/opt/odoo/addons/base/models/res_partner.py", line 42, in create\n'
               '    raise ValueError\n'
               'psycopg2.errors.UniqueViolation: duplicate key value violates '
               'unique constraint "res_partner_email_uniq"')
        out = sanitizer.sanitize(raw)
        self.assertNotIn(".py", out)
        self.assertNotIn("line 42", out)
        self.assertNotIn("res_partner_email_uniq", out)
        self.assertNotIn("psycopg2", out)
        self.assertIn("already exists", out)

    def test_sanitizer_maps_access(self):
        self.assertIn("Access denied", sanitizer.sanitize("odoo.exceptions.AccessError: Access Denied"))

    def test_sanitizer_no_check_constraint_or_row_leak(self):
        raw = ('new row for relation "account_move" violates check constraint '
               '"account_move_check_amount"\n'
               'DETAIL:  Failing row contains (42, draft, 999.99, secret_customer_ref).')
        out = sanitizer.sanitize(raw)
        self.assertNotIn("account_move", out)
        self.assertNotIn("secret_customer_ref", out)
        self.assertNotIn("DETAIL", out)
        self.assertNotIn("check constraint", out)

    def test_sanitizer_strips_dotted_token(self):
        out = sanitizer.sanitize("Invalid field 'odoo.addons.secret_module.models.thing'")
        self.assertNotIn("secret_module", out)
        self.assertNotIn("odoo.addons", out)

    # -- formatter ----------------------------------------------------------

    def test_smart_default_fields(self):
        fields = formatters.smart_default_fields(self.env, "res.partner", cap=10)
        self.assertIn("name", fields)
        self.assertLessEqual(len(fields), 10)
        # Expensive types are excluded from smart defaults.
        self.assertNotIn("image_1920", fields)

    def test_safe_read_drops_bad_fields(self):
        # A field that cannot be read must not fail the whole record read.
        data = formatters.safe_read(self.partner, ["name", "no_such_field_xyz"])
        self.assertEqual(data["name"], "Res Target")
        self.assertNotIn("no_such_field_xyz", data)
        self.assertEqual(data["id"], self.partner.id)

    def test_record_to_text_tz(self):
        text = formatters.record_to_text(self.env, "res.partner",
                                         self.partner.read(["name", "phone"])[0])
        self.assertIn("res.partner/%s" % self.partner.id, text)
        self.assertIn("Res Target", text)

    # -- aggregate normalization (proper cross-version fallback) -------------

    def test_normalize_read_group(self):
        raw = [{
            "is_company": True,
            "__count": 3,
            "amount_total": 100.0,
            "__domain": [["is_company", "=", True]],
            "__context": {"lang": "en_US"},
        }]
        out = normalize_read_group(raw, ["is_company"], ["amount_total:sum", "__count"])
        row = out[0]
        self.assertIn("__extra_domain", row)
        self.assertNotIn("__domain", row)
        self.assertNotIn("__context", row)
        self.assertEqual(row["__count"], 3)
        self.assertEqual(row["amount_total:sum"], 100.0)
        # Bare source field must NOT survive: matches the Odoo 19 shape.
        self.assertNotIn("amount_total", row)

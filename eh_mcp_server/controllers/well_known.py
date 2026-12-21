"""OAuth 2.1 Protected Resource Metadata (RFC 9728) endpoint.

Served unauthenticated so MCP clients can discover it before authenticating.
Phase 0 authenticates with dedicated API keys; this document is informational
and gives the WWW-Authenticate header a valid target. The full OAuth resource
server (audience validation, authorization_servers) lands in the Pro tier.
"""

from odoo import http
from odoo.http import request


class EhMcpWellKnown(http.Controller):

    @http.route("/.well-known/oauth-protected-resource", type="http", auth="none",
                methods=["GET"], csrf=False)
    def protected_resource_metadata(self, **kw):
        base = request.httprequest.url_root.rstrip("/")
        params = request.env["ir.config_parameter"].sudo()
        as_raw = params.get_param("eh_mcp.oauth_authorization_servers", "")
        doc = {
            "resource": "%s/mcp" % base,
            "scopes_supported": ["eh_mcp"],
            "bearer_methods_supported": ["header"],
            "resource_documentation": "https://erpheritage.com.au",
        }
        servers = [s.strip() for s in (as_raw or "").split(",") if s.strip()]
        if servers:
            doc["authorization_servers"] = servers
        return request.make_json_response(doc)

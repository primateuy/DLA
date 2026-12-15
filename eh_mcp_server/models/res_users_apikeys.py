"""Dedicated scoped API keys for MCP.

We mint keys with a dedicated scope so an MCP-scoped key is limited to MCP.
Note the other direction is not isolated: Odoo's credential check treats a
null-scope (global) key as matching ANY scope, so a user's existing global RPC
key also authenticates to MCP. That key already grants full RPC access, so it is
not extra exposure; if you want strict MCP-only access, issue scoped keys and
avoid global ones. The _generate signature differs across versions (16/17 take
(scope, name); 18/19 add expiration_date), so we wrap it in one version-safe
helper.
"""

from odoo import models, release

MCP_SCOPE = "eh_mcp"


class ResUsersApikeys(models.Model):
    _inherit = "res.users.apikeys"

    def _mcp_generate(self, name, expiration_date=None):
        """Mint an MCP-scoped key for the current user. Returns the raw key.

        The raw key is shown once; only its hash is stored by Odoo.
        """
        if release.version_info[0] >= 18:
            return self._generate(MCP_SCOPE, name, expiration_date)
        return self._generate(MCP_SCOPE, name)

    def _mcp_check(self, key):
        """Resolve an MCP key to a user id, or return False.

        A global (null-scope) key also matches, matching Odoo's own SQL rule.
        """
        if not key:
            return False
        try:
            return self.sudo()._check_credentials(scope=MCP_SCOPE, key=key)
        except Exception:
            return False

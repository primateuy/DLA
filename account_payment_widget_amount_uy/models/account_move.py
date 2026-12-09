# Copyright 2026 Primate
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import logging

from odoo import _, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    _inherit = "account.move"

    def js_assign_outstanding_line(self, line_id):
        """Imputa parcialmente el crédito/débito pendiente que eligió el usuario.

        El módulo OCA `account_payment_widget_amount` corrige el *resultado* de la
        conciliación (pisa los importes que devuelve `_prepare_reconciliation_amls`)
        y al hacerlo pierde la coherencia entre el importe en moneda de la compañía
        y el importe en moneda de cada línea: en un comprobante que no está en la
        moneda de la compañía deja el saldo contable en cero, y con un importe
        negativo infla la deuda en lugar de reducirla.

        Acá se hace lo contrario: se recorta la *entrada* —el saldo disponible de la
        línea elegida— y se deja que el core calcule el parcial y la diferencia de
        cambio como lo hace siempre. Para que la lógica de la OCA quede inerte se
        retira `paid_amount` del contexto antes de llamar al super.
        """
        self.ensure_one()
        context = dict(self.env.context)
        paid_amount = context.pop("paid_amount", 0.0) or 0.0
        move = self.with_context(context)

        # Campo vacío (o cero): comportamiento estándar de Odoo, intacto.
        if self.currency_id.is_zero(paid_amount):
            return super(AccountMove, move).js_assign_outstanding_line(line_id)

        if paid_amount < 0.0:
            raise UserError(
                _("El importe a imputar debe ser mayor que cero.")
            )

        line = self.env["account.move.line"].browse(line_id)
        available = move._payment_widget_uy_available_amount(line)

        # Se pidió todo lo disponible (o más): no hay nada que recortar.
        if self.currency_id.compare_amounts(paid_amount, available) >= 0:
            return super(AccountMove, move).js_assign_outstanding_line(line_id)

        _logger.debug(
            "Imputación parcial sobre %s: %s de %s (moneda %s)",
            self.display_name,
            paid_amount,
            available,
            self.currency_id.name,
        )
        move = move.with_context(
            payment_widget_uy_line_id=line.id,
            payment_widget_uy_move_id=self.id,
            payment_widget_uy_amount=paid_amount,
        )
        return super(AccountMove, move).js_assign_outstanding_line(line_id)

    def _payment_widget_uy_available_amount(self, line):
        """Saldo disponible de la línea pendiente, en la moneda del comprobante.

        Replica el cálculo que hace el widget de Odoo en
        `_compute_payments_widget_to_reconcile_info`: es el importe que el usuario
        ve en el recuadro, y por lo tanto la moneda en la que teclea el parcial.
        """
        self.ensure_one()
        if line.currency_id == self.currency_id:
            return abs(line.amount_residual_currency)
        return line.company_currency_id._convert(
            abs(line.amount_residual),
            self.currency_id,
            self.company_id,
            line.date,
        )

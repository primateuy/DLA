# Copyright 2026 Primate
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import math

from odoo import api, models


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    @api.model
    def _prepare_reconciliation_amls(self, values_list, shadowed_aml_values=None):
        """Recorta el saldo de la línea elegida antes de que el core concilie.

        El core arma un diccionario por línea con `amount_residual` (moneda de la
        compañía) y `amount_residual_currency` (moneda de la línea), y concilia el
        mínimo entre las dos puntas. Si se baja el saldo de la línea pendiente al
        importe pedido, el parcial resultante es exactamente ese importe y la
        diferencia de cambio la calcula el core, sin tocar el resultado.
        """
        line_id = self.env.context.get("payment_widget_uy_line_id")
        amount = self.env.context.get("payment_widget_uy_amount")
        if line_id and amount:
            move = self.env["account.move"].browse(
                self.env.context.get("payment_widget_uy_move_id")
            )
            for values in values_list:
                if values["aml"].id == line_id:
                    self._payment_widget_uy_limit_residual(values, move, amount)
                    break
        return super()._prepare_reconciliation_amls(
            values_list, shadowed_aml_values=shadowed_aml_values
        )

    @api.model
    def _payment_widget_uy_limit_residual(self, values, move, amount):
        """Limita el saldo del diccionario `values` al importe pedido.

        `amount` viene en la moneda del comprobante, que es la que muestra el
        widget. Se recortan los dos saldos —el de la compañía y el de la moneda de
        la línea— manteniendo la proporción entre ellos, para no inventar una
        diferencia de cambio que el core después tendría que corregir.
        """
        aml = values["aml"]
        company_currency = aml.company_currency_id
        residual = values["amount_residual"]
        residual_currency = values["amount_residual_currency"]

        if aml.currency_id == move.currency_id:
            # Misma moneda que el comprobante: el importe tecleado se compara
            # directamente contra el saldo en moneda de la línea.
            limit = aml.currency_id.round(amount)
            if (
                aml.currency_id.is_zero(residual_currency)
                or aml.currency_id.compare_amounts(abs(residual_currency), limit) <= 0
            ):
                return
            ratio = limit / abs(residual_currency)
            new_residual_currency = math.copysign(limit, residual_currency)
            new_residual = company_currency.round(residual * ratio)
        else:
            # Monedas distintas: el widget convirtió el saldo a la moneda del
            # comprobante, así que el importe tecleado se vuelve a llevar a la
            # moneda de la compañía con el mismo tipo de cambio.
            limit = company_currency.round(
                move.currency_id._convert(
                    amount, company_currency, move.company_id, aml.date
                )
            )
            if (
                company_currency.is_zero(residual)
                or company_currency.compare_amounts(abs(residual), limit) <= 0
            ):
                return
            ratio = limit / abs(residual)
            new_residual = math.copysign(limit, residual)
            new_residual_currency = aml.currency_id.round(residual_currency * ratio)

        values["amount_residual"] = new_residual
        values["amount_residual_currency"] = new_residual_currency

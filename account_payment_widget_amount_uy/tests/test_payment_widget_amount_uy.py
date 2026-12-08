# Copyright 2026 Primate
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestPaymentWidgetAmountUy(AccountTestInvoicingCommon):
    """Imputación parcial desde el widget de pagos, con y sin moneda extranjera."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fecha = fields.Date.from_string("2017-01-01")
        cls.moneda_compania = cls.company_data["currency"]
        # Moneda extranjera de los fixtures: 1 de compañía = 2 extranjeras en 2017.
        cls.moneda_extranjera = cls.currency_data["currency"]
        # Moneda con un tipo de cambio parecido al del peso uruguayo contra el
        # dólar: ahí el defecto de la OCA se ve en toda su dimensión.
        cls.moneda_peso = cls.setup_multi_currency_data(
            default_values={"name": "Peso de prueba", "symbol": "$P"},
            rate2016=40.0,
            rate2017=40.2,
        )["currency"]

    # -- helpers -----------------------------------------------------------

    def _crear_factura(self, importe, moneda):
        """Factura de cliente posteada, de una línea y sin impuestos.

        Se crea primero el comprobante vacío y recién después la línea: en esta
        base `pc_account_currency` reasigna la cuenta a cobrar dentro del `create`
        y, si el comprobante ya nace con líneas, el recálculo de los plazos de pago
        del core revienta. Es una fragilidad propia de esa base, ajena a este
        módulo.
        """
        factura = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner_a.id,
                "invoice_date": self.fecha,
                "date": self.fecha,
                "currency_id": moneda.id,
            }
        )
        factura.write(
            {
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "producto",
                            "quantity": 1.0,
                            "price_unit": importe,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ]
            }
        )
        factura.action_post()
        return factura

    def _crear_adelanto(self, importe, moneda):
        """Cobro sin factura: queda como crédito pendiente del cliente."""
        pago = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner_a.id,
                "amount": importe,
                "currency_id": moneda.id,
                "date": self.fecha,
                "journal_id": self.company_data["default_journal_bank"].id,
            }
        )
        pago.action_post()
        return pago.move_id.line_ids.filtered(
            lambda linea: linea.account_id.account_type == "asset_receivable"
        )

    def _linea_cobrar(self, factura):
        return factura.line_ids.filtered(
            lambda linea: linea.account_id.account_type == "asset_receivable"
        )

    def _importe_en_widget(self, factura, linea_adelanto):
        """El importe que el usuario ve en el recuadro de créditos pendientes."""
        factura.invalidate_recordset(["invoice_outstanding_credits_debits_widget"])
        contenido = factura.invoice_outstanding_credits_debits_widget["content"]
        coincidencias = [c for c in contenido if c["id"] == linea_adelanto.id]
        self.assertTrue(
            coincidencias, "El adelanto no aparece en el widget de la factura"
        )
        return coincidencias[0]["amount"]

    def _imputar(self, factura, linea_adelanto, importe=None):
        contexto = {} if importe is None else {"paid_amount": importe}
        factura.with_context(**contexto).js_assign_outstanding_line(linea_adelanto.id)
        factura.invalidate_recordset()

    # -- casos -------------------------------------------------------------

    def test_parcial_en_moneda_de_la_compania(self):
        """El caso de negocio: adelanto repartido a mano entre facturas."""
        factura = self._crear_factura(200000.0, self.moneda_compania)
        adelanto = self._crear_adelanto(100000.0, self.moneda_compania)

        self._imputar(factura, adelanto, 20000.0)

        self.assertAlmostEqual(factura.amount_residual, 180000.0)
        self.assertEqual(factura.payment_state, "partial")
        self.assertAlmostEqual(adelanto.amount_residual, -80000.0)
        # Todo en moneda de la compañía: no corresponde diferencia de cambio.
        partial = (adelanto.matched_debit_ids + adelanto.matched_credit_ids)
        self.assertFalse(partial.exchange_move_id)

    def test_parcial_con_factura_en_moneda_extranjera(self):
        """Regresión del defecto del módulo OCA.

        Con la factura en otra moneda, la OCA tomaba el importe tecleado como si
        fuera de la compañía: dejaba la factura casi entera y el saldo contable en
        cero. Acá los dos saldos tienen que quedar coherentes.
        """
        factura = self._crear_factura(40000.0, self.moneda_extranjera)
        adelanto = self._crear_adelanto(30000.0, self.moneda_compania)
        self.assertAlmostEqual(self._importe_en_widget(factura, adelanto), 60000.0)

        self._imputar(factura, adelanto, 20000.0)

        linea = self._linea_cobrar(factura)
        self.assertAlmostEqual(factura.amount_residual, 20000.0)
        self.assertAlmostEqual(linea.amount_residual_currency, 20000.0)
        self.assertAlmostEqual(linea.amount_residual, 10000.0)
        self.assertEqual(factura.payment_state, "partial")
        self.assertAlmostEqual(adelanto.amount_residual, -20000.0)

    def test_parcial_con_ambos_en_moneda_extranjera(self):
        """Factura y adelanto en la misma moneda extranjera."""
        factura = self._crear_factura(40000.0, self.moneda_extranjera)
        adelanto = self._crear_adelanto(30000.0, self.moneda_extranjera)

        self._imputar(factura, adelanto, 10000.0)

        linea = self._linea_cobrar(factura)
        self.assertAlmostEqual(linea.amount_residual_currency, 30000.0)
        self.assertAlmostEqual(linea.amount_residual, 15000.0)
        self.assertAlmostEqual(adelanto.amount_residual_currency, -20000.0)

    def test_parcial_con_tipo_de_cambio_alto(self):
        """El caso real de DLA: comprobante y adelanto en pesos, compañía en dólares.

        Era acá donde el módulo OCA mezclaba unidades —comparaba el importe
        tecleado en pesos contra el saldo en moneda de la compañía— y dejaba el
        comprobante casi entero en pesos con el saldo contable en cero.
        """
        factura = self._crear_factura(40000.0, self.moneda_peso)
        adelanto = self._crear_adelanto(100000.0, self.moneda_peso)
        linea = self._linea_cobrar(factura)
        self.assertAlmostEqual(linea.amount_residual, 995.02, places=2)

        self._imputar(factura, adelanto, 20000.0)

        self.assertAlmostEqual(linea.amount_residual_currency, 20000.0, places=2)
        self.assertAlmostEqual(linea.amount_residual, 497.51, places=2)
        # La regresión concreta: el saldo contable no puede quedar en cero.
        self.assertFalse(self.moneda_compania.is_zero(linea.amount_residual))
        self.assertEqual(factura.payment_state, "partial")

    def test_importe_negativo_rechazado(self):
        """Teclear un negativo inflaba factura y adelanto; ahora se rechaza."""
        factura = self._crear_factura(200000.0, self.moneda_compania)
        adelanto = self._crear_adelanto(100000.0, self.moneda_compania)

        with self.assertRaises(UserError):
            self._imputar(factura, adelanto, -20000.0)

        factura.invalidate_recordset()
        self.assertAlmostEqual(factura.amount_residual, 200000.0)
        self.assertEqual(factura.payment_state, "not_paid")

    def test_importe_mayor_al_disponible(self):
        """Pedir de más imputa lo que hay, como el botón estándar."""
        factura = self._crear_factura(200000.0, self.moneda_compania)
        adelanto = self._crear_adelanto(100000.0, self.moneda_compania)

        self._imputar(factura, adelanto, 999999.0)

        self.assertAlmostEqual(factura.amount_residual, 100000.0)
        self.assertTrue(adelanto.reconciled)

    def test_sin_importe_comportamiento_estandar(self):
        """Con el campo vacío, Odoo imputa el mínimo entre crédito y saldo."""
        factura = self._crear_factura(80000.0, self.moneda_compania)
        adelanto = self._crear_adelanto(100000.0, self.moneda_compania)

        self._imputar(factura, adelanto)

        self.assertAlmostEqual(factura.amount_residual, 0.0)
        # Segun el diario de la cuenta transitoria, el core deja "paid" o "in_payment".
        self.assertIn(factura.payment_state, ("paid", "in_payment"))
        self.assertAlmostEqual(adelanto.amount_residual, -20000.0)

    def test_imputacion_reversible(self):
        """Quitar el parcial devuelve la factura y el adelanto a su estado previo."""
        factura = self._crear_factura(40000.0, self.moneda_extranjera)
        adelanto = self._crear_adelanto(30000.0, self.moneda_compania)

        self._imputar(factura, adelanto, 20000.0)
        partial = (adelanto.matched_debit_ids + adelanto.matched_credit_ids)
        self.assertEqual(len(partial), 1)

        factura.js_remove_outstanding_partial(partial.id)
        factura.invalidate_recordset()
        adelanto.invalidate_recordset()

        self.assertAlmostEqual(factura.amount_residual, 40000.0)
        self.assertEqual(factura.payment_state, "not_paid")
        self.assertAlmostEqual(adelanto.amount_residual, -30000.0)

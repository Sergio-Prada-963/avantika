# -*- coding: utf-8 -*-
from odoo import api, fields, models

from ..models.res_currency import TRM_DIGITS, UNITS_HELP, rate_to_trm, trm_to_rate, trm_was_edited


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    expected_currency_rate = fields.Float(
        compute='_compute_expected_currency_rate',
        digits=0,
    )
    # Tasa interna (moneda del pago por 1 peso); el usuario digita la TRM en
    # `currency_trm`.
    manual_currency_rate = fields.Float(
        string="Currency Rate",
        digits=0,
    )
    manual_currency_rate_is_manual = fields.Boolean()
    currency_trm_units = fields.Float(
        string="Unidades TRM",
        digits=TRM_DIGITS,
        default=1.0,
        help=UNITS_HELP,
    )
    currency_trm = fields.Float(
        string="TRM",
        digits=TRM_DIGITS,
        compute='_compute_currency_trm',
        inverse='_inverse_currency_trm',
        help="Pesos por 1 unidad de la moneda del pago. Por defecto propone la "
             "TRM de la factura; digite la TRM que liquidó el banco. La "
             "diferencia en cambio sale de la diferencia entre las dos.",
    )
    currency_rate_warning = fields.Char(compute='_compute_currency_rate_warning')

    @api.depends('currency_id', 'company_id', 'payment_date')
    def _compute_expected_currency_rate(self):
        for wizard in self:
            if wizard.currency_id:
                wizard.expected_currency_rate = self.env['res.currency']._get_conversion_rate(
                    from_currency=wizard.company_id.currency_id,
                    to_currency=wizard.currency_id,
                    company=wizard.company_id,
                    date=wizard.payment_date,
                )
            else:
                wizard.expected_currency_rate = 1

    @api.depends('manual_currency_rate', 'currency_trm_units')
    def _compute_currency_trm(self):
        for wizard in self:
            wizard.currency_trm = rate_to_trm(wizard.manual_currency_rate, wizard.currency_trm_units)

    def _inverse_currency_trm(self):
        for wizard in self:
            wizard.manual_currency_rate = trm_to_rate(wizard.currency_trm, wizard.currency_trm_units)
            wizard.manual_currency_rate_is_manual = True

    @api.depends('currency_id', 'company_id', 'payment_date')
    def _compute_currency_rate_warning(self):
        for wizard in self:
            wizard.currency_rate_warning = wizard.currency_id._get_stale_rate_warning(
                wizard.company_id, wizard.payment_date)

    def _get_proposed_currency_rate(self):
        """TRM de las facturas si todas están en la moneda del pago y tienen
        la misma; si no, la tasa del sistema para la fecha del pago."""
        self.ensure_one()
        moves = self.line_ids.move_id
        rates = {
            round(move.invoice_currency_rate, 12)
            for move in moves
            if move.is_invoice(include_receipts=True)
        }
        if (
            moves
            and all(move.currency_id == self.currency_id for move in moves)
            and len(rates) == 1
            and next(iter(rates))
        ):
            return moves[0].invoice_currency_rate
        return self.expected_currency_rate

    @api.onchange('currency_trm')
    def _onchange_currency_trm(self):
        for wizard in self:
            if trm_was_edited(wizard.currency_trm, wizard.manual_currency_rate, wizard.currency_trm_units):
                wizard.manual_currency_rate = trm_to_rate(wizard.currency_trm, wizard.currency_trm_units)
                wizard.manual_currency_rate_is_manual = True

    @api.onchange('currency_id', 'company_id')
    def _onchange_reset_manual_currency_rate(self):
        for wizard in self:
            wizard.manual_currency_rate = wizard._get_proposed_currency_rate()
            wizard.manual_currency_rate_is_manual = False
            # Misma forma de escribir la TRM que las facturas, si coinciden.
            units = set(wizard.line_ids.move_id.mapped('currency_trm_units'))
            wizard.currency_trm_units = units.pop() if len(units) == 1 and wizard.line_ids.move_id.currency_id == wizard.currency_id else 1.0

    @api.onchange('payment_date')
    def _onchange_payment_date_manual_currency_rate(self):
        for wizard in self:
            if not wizard.manual_currency_rate_is_manual:
                wizard.manual_currency_rate = wizard._get_proposed_currency_rate()

    def refresh_manual_currency_rate(self):
        """Botón 'Tomar tasa del día'."""
        for wizard in self:
            wizard.manual_currency_rate = wizard.expected_currency_rate
            wizard.manual_currency_rate_is_manual = False

    def _get_payment_manual_rate_vals(self, payment_vals):
        self.ensure_one()
        if (
            self.currency_id == self.company_id.currency_id
            or payment_vals.get('currency_id') != self.currency_id.id
        ):
            return {}
        return {
            # Nunca dejar pasar una tasa en 0.
            'manual_currency_rate': self.manual_currency_rate or self._get_proposed_currency_rate(),
            'manual_currency_rate_is_manual': True,
            'currency_trm_units': self.currency_trm_units or 1.0,
        }

    def _create_payment_vals_from_wizard(self, batch_result):
        payment_vals = super()._create_payment_vals_from_wizard(batch_result)
        payment_vals.update(self._get_payment_manual_rate_vals(payment_vals))
        return payment_vals

    def _create_payment_vals_from_batch(self, batch_result):
        # Pagos sin agrupar (uno por factura): antes no recibían la TRM y
        # quedaban con la tasa del sistema.
        payment_vals = super()._create_payment_vals_from_batch(batch_result)
        payment_vals.update(self._get_payment_manual_rate_vals(payment_vals))
        return payment_vals

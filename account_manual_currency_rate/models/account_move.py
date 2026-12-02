# -*- coding: utf-8 -*-
from odoo import api, fields, models

from .res_currency import TRM_DIGITS, UNITS_HELP, rate_to_trm, trm_to_rate, trm_was_edited


class AccountMove(models.Model):
    _inherit = 'account.move'

    # Odoo's native invoice_currency_rate is a stored compute that depends on
    # invoice_date (among others): editing the date always retriggers it and
    # overwrites whatever rate the user had typed manually.
    #
    # `inverse` (not @api.onchange) is used to detect the manual edit: it is
    # called by the ORM itself whenever the field is written directly instead
    # of through its own compute callback -- both from a live form edit and
    # from a plain write() -- so it does not depend on how/when the web
    # client happens to dispatch onchange RPCs for a given field.
    invoice_currency_rate = fields.Float(inverse='_inverse_invoice_currency_rate')
    invoice_currency_rate_is_manual = fields.Boolean(copy=False)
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
        help="Pesos por 1 unidad de la moneda de la factura. Si la factura viene "
             "de una orden de compra, trae la TRM de la orden.",
    )
    currency_rate_warning = fields.Char(compute='_compute_currency_rate_warning')

    @api.depends('invoice_currency_rate', 'currency_trm_units')
    def _compute_currency_trm(self):
        for move in self:
            move.currency_trm = rate_to_trm(move.invoice_currency_rate, move.currency_trm_units)

    def _inverse_currency_trm(self):
        for move in self:
            move.invoice_currency_rate = trm_to_rate(move.currency_trm, move.currency_trm_units)
            move.invoice_currency_rate_is_manual = True

    @api.depends('currency_id', 'company_id', 'invoice_date', 'date', 'move_type')
    def _compute_currency_rate_warning(self):
        for move in self:
            move.currency_rate_warning = move.is_invoice(include_receipts=True) and move.currency_id._get_stale_rate_warning(
                move.company_id, move.invoice_date or move.date or fields.Date.context_today(move))

    @api.onchange('currency_trm')
    def _onchange_currency_trm(self):
        for move in self:
            if trm_was_edited(move.currency_trm, move.invoice_currency_rate, move.currency_trm_units):
                move.invoice_currency_rate = trm_to_rate(move.currency_trm, move.currency_trm_units)
                move.invoice_currency_rate_is_manual = True

    def _inverse_invoice_currency_rate(self):
        for move in self:
            move.invoice_currency_rate_is_manual = True

    @api.onchange('currency_id')
    def _onchange_currency_id_reset_manual_rate(self):
        for move in self:
            move.invoice_currency_rate_is_manual = False

    def _compute_invoice_currency_rate(self):
        manual_moves = self.filtered('invoice_currency_rate_is_manual')
        preserved_rates = {move.id: move.invoice_currency_rate for move in manual_moves}
        super()._compute_invoice_currency_rate()
        for move in manual_moves:
            move.invoice_currency_rate = preserved_rates[move.id]

    def refresh_invoice_currency_rate(self):
        res = super().refresh_invoice_currency_rate()
        self.invoice_currency_rate_is_manual = False
        return res

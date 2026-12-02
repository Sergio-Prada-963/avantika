# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .res_currency import TRM_DIGITS, UNITS_HELP, rate_to_trm, trm_to_rate, trm_was_edited


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    # Native currency_rate is a plain compute field (no readonly=False), so
    # it is not editable by the user. Unlock it; the user edits it through
    # the TRM field (pesos per 1 foreign unit), which stores the inverse.
    currency_rate = fields.Float(readonly=False)
    currency_rate_is_manual = fields.Boolean(
        copy=False,
        help="La TRM la digitó el usuario: no se recalcula al cambiar la fecha "
             "de la orden.")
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
        help="Pesos por 1 unidad de la moneda de la orden. Pasa a la factura "
             "creada desde la orden. Se puede cambiar mientras la orden no "
             "tenga facturas publicadas.",
    )
    expected_currency_rate = fields.Float(
        compute='_compute_expected_currency_rate',
        digits=0,
        help="Currency rate coming from the currency rate table for the order "
             "date (used by the 'Tomar tasa del día' button).",
    )
    currency_rate_locked = fields.Boolean(compute='_compute_currency_rate_locked')
    currency_rate_warning = fields.Char(compute='_compute_currency_rate_warning')

    def _compute_currency_rate(self):
        # Native recompute (currency, date) must not overwrite a TRM typed by
        # the user.
        manual_orders = self.filtered('currency_rate_is_manual')
        preserved = {order.id: order.currency_rate for order in manual_orders}
        super()._compute_currency_rate()
        for order in manual_orders:
            order.currency_rate = preserved[order.id]

    @api.depends('currency_rate', 'currency_trm_units')
    def _compute_currency_trm(self):
        for order in self:
            order.currency_trm = rate_to_trm(order.currency_rate, order.currency_trm_units)

    def _inverse_currency_trm(self):
        for order in self:
            order.currency_rate = trm_to_rate(order.currency_trm, order.currency_trm_units)
            order.currency_rate_is_manual = True

    @api.depends('state', 'invoice_ids.state')
    def _compute_currency_rate_locked(self):
        for order in self:
            order.currency_rate_locked = order.state == 'cancel' or any(
                move.state == 'posted' for move in order.invoice_ids)

    @api.depends('currency_id', 'company_id', 'date_order')
    def _compute_currency_rate_warning(self):
        for order in self:
            date = (order.date_order or fields.Datetime.now()).date()
            order.currency_rate_warning = order.currency_id._get_stale_rate_warning(order.company_id, date)

    @api.onchange('currency_trm')
    def _onchange_currency_trm(self):
        for order in self:
            if trm_was_edited(order.currency_trm, order.currency_rate, order.currency_trm_units):
                order.currency_rate = trm_to_rate(order.currency_trm, order.currency_trm_units)
                order.currency_rate_is_manual = True

    @api.onchange('currency_id')
    def _onchange_currency_id_reset_manual_rate(self):
        for order in self:
            order.currency_rate_is_manual = False
            order.currency_rate = order.expected_currency_rate

    def write(self, vals):
        if 'currency_rate' in vals:
            locked = self.filtered(lambda o: o.currency_rate_locked and o.currency_rate != vals['currency_rate'])
            if locked:
                raise UserError(_(
                    "No se puede cambiar la TRM de %s: la orden ya tiene facturas "
                    "publicadas o está cancelada.", ', '.join(locked.mapped('name'))))
        res = super().write(vals)
        if 'currency_rate' in vals:
            # Las facturas en borrador creadas desde la orden toman la nueva TRM.
            for order in self:
                drafts = order.invoice_ids.filtered(
                    lambda m: m.state == 'draft' and m.currency_id == order.currency_id)
                if drafts and order.currency_id != order.company_id.currency_id:
                    drafts.write({
                        'invoice_currency_rate': order.currency_rate,
                        'invoice_currency_rate_is_manual': True,
                        'currency_trm_units': order.currency_trm_units,
                    })
        return res

    @api.depends('currency_id', 'date_order', 'company_id')
    def _compute_expected_currency_rate(self):
        for order in self:
            if order.currency_id:
                order.expected_currency_rate = self.env['res.currency']._get_conversion_rate(
                    from_currency=order.company_id.currency_id,
                    to_currency=order.currency_id,
                    company=order.company_id,
                    date=(order.date_order or fields.Datetime.now()).date(),
                )
            else:
                order.expected_currency_rate = 1

    @api.constrains('currency_rate')
    def _check_currency_rate(self):
        for order in self:
            if (
                order.currency_id
                and order.company_id
                and order.currency_id != order.company_id.currency_id
                and order.currency_rate <= 0
            ):
                raise ValidationError(_("The currency rate must be strictly positive."))

    def refresh_currency_rate(self):
        """Botón 'Tomar tasa del día'."""
        for order in self:
            order.currency_rate_is_manual = False
            order.currency_rate = order.expected_currency_rate

    # Purchase has no pricelist-driven "Update Prices" button like sale.order
    # (vendor prices come from product.supplierinfo, not a pricelist), and
    # line price_unit is not recomputed when the order's currency changes
    # (currency_id/currency_rate are not in
    # _compute_price_unit_and_date_planned_and_name's depends). Duplicate the
    # same "suggest + manual trigger" UX as sale's Update Prices button.
    show_update_currency_rate_prices = fields.Boolean(store=False)

    @api.onchange('currency_id')
    def _onchange_currency_id_show_update_prices(self):
        if self.order_line and self._origin.currency_id != self.currency_id:
            self.show_update_currency_rate_prices = True

    def _convert_to_order_currency_with_manual_rate(self, amount, from_currency, date):
        """Like from_currency._convert(amount, self.currency_id, ...), but the
        final leg from company currency to the order currency uses the
        manual `currency_rate` instead of always looking up the table."""
        self.ensure_one()
        company_currency = self.company_id.currency_id
        if from_currency != company_currency:
            # No manual override exists for this pair; fall back to the table
            # only to bring the amount into company currency first.
            amount = from_currency._convert(amount, company_currency, self.company_id, date, False)
        if self.currency_id == company_currency:
            return amount
        rate = self.currency_rate or self.expected_currency_rate
        return self.currency_id.round(amount * rate)

    def action_update_prices(self):
        # Does NOT reuse _compute_price_unit_and_date_planned_and_name
        # directly: that method silently skips a line whenever it already
        # has a price and there is no seller-specific pricing to convert
        # from — exactly the common case, which made the button appear to
        # do nothing. A button the user clicks on purpose should always
        # recompute, so the same pricing formulas are applied here
        # unconditionally instead, using the manual currency_rate rather
        # than a fresh table lookup.
        AccountTax = self.env['account.tax']
        for order in self:
            lines = order.order_line.filtered(lambda l: l.product_id and not l.display_type and not l.invoice_lines)
            for line in lines:
                date = order.date_order or fields.Date.context_today(line)
                if line.selected_seller_id:
                    seller = line.selected_seller_id
                    new_price = AccountTax._fix_tax_included_price_company(
                        seller.price, line.product_id.supplier_taxes_id, line.tax_ids, line.company_id)
                    new_price = order._convert_to_order_currency_with_manual_rate(new_price, seller.currency_id, date)
                    new_price = seller.product_uom_id._compute_price(new_price, line.product_uom_id)
                else:
                    po_line_uom = line.product_uom_id or line.product_id.uom_id
                    new_price = AccountTax._fix_tax_included_price_company(
                        line.product_id.uom_id._compute_price(line.product_id.standard_price, po_line_uom),
                        line.product_id.supplier_taxes_id, line.tax_ids, line.company_id)
                    new_price = order._convert_to_order_currency_with_manual_rate(new_price, line.product_id.cost_currency_id, date)
                line._reset_price_unit(new_price)
            order.show_update_currency_rate_prices = False

    def _prepare_invoice(self):
        invoice_vals = super()._prepare_invoice()
        if self.currency_id != self.company_id.currency_id:
            invoice_vals['invoice_currency_rate'] = self.currency_rate
            invoice_vals['invoice_currency_rate_is_manual'] = True
            invoice_vals['currency_trm_units'] = self.currency_trm_units
        return invoice_vals

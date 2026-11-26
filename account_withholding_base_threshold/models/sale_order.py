# -*- coding: utf-8 -*-
from odoo import api, fields, models


class SaleOrder(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 'wbt.withholding.mixin']

    city_declaration_id = fields.Many2one(
        'res.city',
        string='Forzar ciudad ReteICA',
        copy=False,
        help="Vacío por defecto: bienes toman la ciudad de la bodega de salida "
             "y servicios la de la dirección de entrega. Si se llena, manda "
             "sobre todas las líneas y pasa a la factura.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        orders = super(SaleOrder, self.with_context(wbt_doc_op=True)).create(vals_list)
        orders = orders.with_context(wbt_doc_op=False)
        orders._wbt_sync_withholding_taxes()
        return orders

    def write(self, vals):
        return self._wbt_write_new_lines(
            vals, lambda v: super(SaleOrder, self.with_context(wbt_doc_op=True)).write(v))

    def action_update_taxes(self):
        # Botón "Actualizar impuestos": único recálculo de las líneas existentes.
        res = super().action_update_taxes()
        self._wbt_sync_withholding_taxes()
        return res

    def _prepare_invoice(self):
        values = super()._prepare_invoice()
        values['city_declaration_id'] = self.city_declaration_id.id
        return values

    # ------------------------------------------------------------------
    # Implementación del mixin
    # ------------------------------------------------------------------
    def _wbt_type_tax_use(self):
        return 'sale'

    def _wbt_is_editable(self):
        # A9: ni bloqueadas, ni canceladas, ni ya facturadas
        self.ensure_one()
        return (
            self.state != 'cancel'
            and not self.locked
            and not self.order_line._origin.invoice_lines
        )

    def _wbt_lines(self):
        return self.order_line.filtered(lambda l: not l.display_type and not l.is_downpayment)

    def _wbt_lines_field(self):
        return 'order_line'

    def _wbt_date(self):
        return self.date_order or fields.Date.context_today(self)

    def _wbt_line_city(self, line, kind):
        if self.city_declaration_id:
            return self.city_declaration_id
        if kind == 'service':
            return (self.partner_shipping_id or self.partner_id).city_id
        if kind == 'goods':
            return self.warehouse_id.partner_id.city_id
        return self.env['res.city']


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if lines:
            lines.order_id._wbt_sync_new_lines(lines)
        return lines

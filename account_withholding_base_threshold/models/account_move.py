# -*- coding: utf-8 -*-
from odoo import _, api, fields, models

MOVE_TYPE_TAX_USE = {
    'out_invoice': 'sale',
    'out_refund': 'sale',
    'out_receipt': 'sale',
    'in_invoice': 'purchase',
    'in_refund': 'purchase',
    'in_receipt': 'purchase',
}


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'wbt.withholding.mixin']

    city_declaration_id = fields.Many2one(
        'res.city',
        string='Forzar ciudad ReteICA',
        copy=False,
        help="Vacío por defecto: la ciudad del ReteICA se toma línea por línea "
             "(bienes: bodega de salida/recepción; servicios: dirección de "
             "entrega en ventas o ciudad del servicio en compras). Si se llena, "
             "manda sobre todas las líneas.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        moves = super(AccountMove, self.with_context(wbt_doc_op=True)).create(vals_list)
        moves = moves.with_context(wbt_doc_op=False)
        moves._wbt_sync_withholding_taxes()
        return moves

    def write(self, vals):
        return self._wbt_write_new_lines(
            vals, lambda v: super(AccountMove, self.with_context(wbt_doc_op=True)).write(v))

    def action_update_fpos_values(self):
        # Botón "Actualizar impuestos y cuentas": único recálculo de las líneas existentes.
        res = super(AccountMove, self.with_context(wbt_no_tax_log=True)).action_update_fpos_values()
        self._wbt_sync_withholding_taxes()
        for move in self.filtered('partner_id'):
            move.message_post(body=_(
                "Se han vuelto a calcular los impuestos de los productos según la posición fiscal %s.",
                move.fiscal_position_id._get_html_link() if move.fiscal_position_id else ""))
        return res

    # ------------------------------------------------------------------
    # Implementación del mixin
    # ------------------------------------------------------------------
    def _wbt_type_tax_use(self):
        return MOVE_TYPE_TAX_USE.get(self.move_type)

    def _wbt_is_editable(self):
        self.ensure_one()
        return (
            self.state == 'draft'
            and bool(self._wbt_type_tax_use())
            and not self.reversed_entry_id  # A8: notas crédito conservan las retenciones originales
        )

    def _wbt_lines(self):
        # A6: sin secciones ni notas
        return self.invoice_line_ids.filtered(lambda l: l.display_type == 'product')

    def _wbt_lines_field(self):
        return 'invoice_line_ids'

    def _wbt_lines_fields(self):
        return ['invoice_line_ids', 'line_ids']

    def _wbt_date(self):
        return self.invoice_date or self.date or fields.Date.context_today(self)

    def _wbt_line_account(self, line):
        return line.account_id

    def _wbt_line_city(self, line, kind):
        City = self.env['res.city']
        if self.city_declaration_id:
            return self.city_declaration_id
        if not kind:
            return City
        if self._wbt_type_tax_use() == 'sale':
            if kind == 'service':
                return (self.partner_shipping_id or self.partner_id).city_id
            orders = line.sale_line_ids.order_id
            return orders[:1].warehouse_id.partner_id.city_id if orders else City
        # Compras
        order = line.purchase_line_id.order_id
        if not order:
            return City
        warehouse_city = order.picking_type_id.warehouse_id.partner_id.city_id
        if kind == 'service':
            return order.wbt_service_city_id or warehouse_city
        return warehouse_city


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        product_lines = lines.filtered(lambda l: l.display_type == 'product')
        if product_lines:
            product_lines.move_id._wbt_sync_new_lines(product_lines)
        return lines

    def write(self, vals):
        tracked = self.filtered(lambda l: l.display_type == 'product' and l.move_id.state == 'draft')
        return self.env['wbt.withholding.mixin']._wbt_write_logging_taxes(
            tracked, 'move_id', vals, super().write)

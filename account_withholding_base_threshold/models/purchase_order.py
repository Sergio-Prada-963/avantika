# -*- coding: utf-8 -*-
from odoo import _, api, fields, models


class PurchaseOrder(models.Model):
    _name = 'purchase.order'
    _inherit = ['purchase.order', 'wbt.withholding.mixin']

    wbt_service_city_id = fields.Many2one(
        'res.city',
        string='Ciudad del servicio (ReteICA)',
        help="Ciudad donde se presta el servicio comprado. Si está vacía, los "
             "servicios usan la ciudad de la bodega que recibe. Los bienes "
             "siempre usan la ciudad de la bodega que recibe.",
    )
    # Compras no trae de forma nativa el botón "Actualizar impuestos" de ventas.
    show_update_fpos = fields.Boolean(string="Ha cambiado la posición fiscal", store=False)

    @api.onchange('fiscal_position_id')
    def _onchange_fpos_id_show_update_fpos(self):
        if self.order_line and self._origin.fiscal_position_id != self.fiscal_position_id:
            self.show_update_fpos = True

    def action_update_taxes(self):
        self.ensure_one()
        self.order_line.filtered(lambda l: not l.display_type).with_context(wbt_no_tax_log=True)._compute_tax_id()
        self._wbt_sync_withholding_taxes()
        self.show_update_fpos = False
        if self.partner_id:
            self.message_post(body=_(
                "Se han vuelto a calcular los impuestos de los productos según la posición fiscal %s.",
                self.fiscal_position_id._get_html_link() if self.fiscal_position_id else ""))

    @api.model_create_multi
    def create(self, vals_list):
        # purchase.order.fiscal_position_id no es computado guardado: el núcleo
        # solo lo llena con un onchange de partner_id que no corre al crear
        # por código.
        for vals in vals_list:
            if vals.get('partner_id') and not vals.get('fiscal_position_id'):
                partner = self.env['res.partner'].browse(vals['partner_id'])
                vals['fiscal_position_id'] = self.env['account.fiscal.position']._get_fiscal_position(partner).id
        orders = super(PurchaseOrder, self.with_context(wbt_doc_op=True)).create(vals_list)
        orders = orders.with_context(wbt_doc_op=False)
        orders._wbt_sync_withholding_taxes()
        return orders

    def write(self, vals):
        return self._wbt_write_new_lines(
            vals, lambda v: super(PurchaseOrder, self.with_context(wbt_doc_op=True)).write(v))

    # ------------------------------------------------------------------
    # Implementación del mixin
    # ------------------------------------------------------------------
    def _wbt_type_tax_use(self):
        return 'purchase'

    def _wbt_is_editable(self):
        # A9: ni bloqueadas, ni canceladas, ni ya facturadas
        self.ensure_one()
        return (
            self.state != 'cancel'
            and not self.locked
            and not self.order_line._origin.invoice_lines
        )

    def _wbt_lines(self):
        return self.order_line.filtered(lambda l: not l.display_type)

    def _wbt_lines_field(self):
        return 'order_line'

    def _wbt_date(self):
        return self.date_order or fields.Date.context_today(self)

    def _wbt_line_city(self, line, kind):
        # A4 compras: bienes -> bodega que recibe; servicios -> ciudad del encabezado
        warehouse_city = self.picking_type_id.warehouse_id.partner_id.city_id
        if kind == 'service':
            return self.wbt_service_city_id or warehouse_city
        if kind == 'goods':
            return warehouse_city
        return self.env['res.city']


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if lines:
            lines.order_id._wbt_sync_new_lines(lines)
        return lines

    def write(self, vals):
        tracked = self.filtered(lambda l: not l.display_type and l.order_id.state != 'cancel')
        return self.env['wbt.withholding.mixin']._wbt_write_logging_taxes(
            tracked, 'order_id', vals, super().write)

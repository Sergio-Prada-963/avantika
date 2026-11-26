# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.tools import float_compare

INVOICE_PENDING_INDICATOR_SELECTION = [
    ('verde', "Verde"),
    ('amarillo', "Amarillo"),
    ('rojo', "Rojo"),
    ('negro', "Negro"),
]

# Mismo dominio que la acción "Pendientes por facturar"
# (views/sale_order_invoice_pending_views.xml); el cron lo necesita en Python.
INVOICE_PENDING_DOMAIN = [
    ('state', '=', 'sale'),
    ('delivered_not_invoiced', '=', True),
]


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    amount_invoiced_posted = fields.Monetary(
        string="Total Facturado",
        compute='_compute_invoice_pending_amounts',
        store=True,
        help="Total (con impuestos) de las facturas de cliente publicadas de "
             "esta orden, menos sus notas crédito publicadas.",
    )
    amount_delivered_to_invoice = fields.Monetary(
        string="Pendiente por Facturar",
        compute='_compute_invoice_pending_amounts',
        store=True,
        help="Valor prorrateado (con impuestos) de lo entregado que aún no se "
             "ha facturado: por cada línea, (cantidad entregada - cantidad "
             "facturada en facturas publicadas) × total de la línea / "
             "cantidad pedida.",
    )
    delivered_not_invoiced = fields.Boolean(
        string="Entregado sin Facturar",
        compute='_compute_invoice_pending_amounts',
        store=True,
        help="Al menos una línea tiene cantidad entregada mayor que la "
             "facturada en facturas publicadas.",
    )
    last_delivery_date = fields.Datetime(
        string="Última Entrega",
        compute='_compute_last_delivery_date',
        store=True,
        help="Fecha de la entrega al cliente más reciente que se validó.",
    )
    invoice_pending_indicator = fields.Selection(
        INVOICE_PENDING_INDICATOR_SELECTION,
        string="Indicador de Facturación",
        compute='_compute_invoice_pending_indicator',
        store=True,
        help="Semáforo según los días transcurridos desde la última entrega, "
             "comparado contra los umbrales de Ventas > Configuración > "
             "Ajustes. Se recalcula todos los días vía la acción planificada.",
    )
    invoice_pending_days = fields.Integer(
        string="Días desde la Entrega",
        compute='_compute_invoice_pending_indicator',
        store=True,
        aggregator=None,
    )

    @api.depends(
        'order_line.qty_delivered',
        'order_line.product_uom_qty',
        'order_line.price_total',
        'order_line.display_type',
        'order_line.is_downpayment',
        'order_line.invoice_lines.move_id.state',
        'order_line.invoice_lines.quantity',
        'order_line.invoice_lines.price_total',
    )
    def _compute_invoice_pending_amounts(self):
        for order in self:
            currency = order.currency_id or order.company_id.currency_id
            invoiced = 0.0
            pending = 0.0
            has_pending = False
            for line in order.order_line:
                for inv_line in line.invoice_lines:
                    move = inv_line.move_id
                    if move.state != 'posted' or move.move_type not in ('out_invoice', 'out_refund'):
                        continue
                    amount = inv_line.price_total * -move.direction_sign
                    if move.currency_id and move.currency_id != currency:
                        amount = move.currency_id._convert(
                            amount, currency, order.company_id,
                            move.invoice_date or fields.Date.context_today(order))
                    invoiced += amount
                if line.display_type or line.is_downpayment:
                    continue
                qty_pending = line.qty_delivered - line.qty_invoiced_posted
                if float_compare(qty_pending, 0.0, precision_rounding=line.product_uom_id.rounding or 0.01) <= 0:
                    continue
                has_pending = True
                if line.product_uom_qty:
                    pending += line.price_total / line.product_uom_qty * qty_pending
            order.amount_invoiced_posted = currency.round(invoiced)
            order.amount_delivered_to_invoice = currency.round(pending)
            order.delivered_not_invoiced = has_pending

    @api.depends('picking_ids.state', 'picking_ids.date_done')
    def _compute_last_delivery_date(self):
        for order in self:
            pickings = order.picking_ids.filtered(
                lambda p: p.state == 'done' and p.location_dest_id.usage == 'customer')
            dates = [d for d in pickings.mapped('date_done') if d]
            order.last_delivery_date = max(dates, default=False)

    @api.depends(
        'last_delivery_date',
        'company_id.sale_invoice_indicador_verde',
        'company_id.sale_invoice_indicador_amarillo',
        'company_id.sale_invoice_indicador_rojo',
    )
    def _compute_invoice_pending_indicator(self):
        today = fields.Date.context_today(self)
        for order in self:
            if not order.last_delivery_date:
                order.invoice_pending_indicator = False
                order.invoice_pending_days = 0
                continue
            delivery_day = fields.Datetime.context_timestamp(order, order.last_delivery_date).date()
            days = (today - delivery_day).days
            company = order.company_id or self.env.company
            if days <= company.sale_invoice_indicador_verde:
                indicator = 'verde'
            elif days <= company.sale_invoice_indicador_amarillo:
                indicator = 'amarillo'
            elif days <= company.sale_invoice_indicador_rojo:
                indicator = 'rojo'
            else:
                indicator = 'negro'
            order.invoice_pending_indicator = indicator
            order.invoice_pending_days = days

    @api.model
    def _cron_recompute_invoice_pending_indicator(self):
        self.search(INVOICE_PENDING_DOMAIN)._compute_invoice_pending_indicator()

    @api.model
    def retrieve_invoice_pending_dashboard(self, domain=None):
        """Órdenes por color del indicador, para las cajas sobre el listado.

        ``domain`` es el dominio completo de la vista (acción + filtros del
        usuario), para contar exactamente lo que se está viendo."""
        groups = self._read_group(domain or [], ['invoice_pending_indicator'], ['__count'])
        counts = {key: 0 for key, _label in INVOICE_PENDING_INDICATOR_SELECTION}
        for indicator, count in groups:
            if indicator:
                counts[indicator] = count
        return counts

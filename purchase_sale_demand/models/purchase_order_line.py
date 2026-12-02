# -*- coding: utf-8 -*-
from odoo import fields, models


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    sale_line_id = fields.Many2one(
        'sale.order.line',
        string="Línea de Venta de Origen",
        index=True,
        help="Línea de venta que originó esta línea de compra, cuando la "
             "orden se generó automáticamente por demanda desde una venta, "
             "o que se vinculó manualmente después. Una misma línea de "
             "venta puede tener varias líneas de compra asociadas (compras "
             "parciales).",
    )

    def _get_sale_demand_moves(self, location_dest):
        """Salidas pendientes de la línea de venta de origen que salen de la
        ubicación donde llega la recepción (o de una ubicación padre). En
        entregas de varios pasos es el primer paso (el picking). Ver
        stock.move._reserve_for_sale_demand."""
        self.ensure_one()
        return self.sale_line_id.move_ids.filtered(
            lambda m: m.state not in ('done', 'cancel')
            and m.product_id == self.product_id
            and m.location_dest_id.usage != 'supplier'
            and location_dest.parent_path.startswith(m.location_id.parent_path)
        )

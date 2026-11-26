# -*- coding: utf-8 -*-
from odoo import models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _update_reserved_quantity_vals(self, need, location_id, lot_id=None, package_id=None, owner_id=None, strict=True):
        # Los movimientos que vienen de una venta (en cualquier paso de la
        # entrega) solo reservan existencias de las ubicaciones configuradas
        # en Compras > Ajustes; el filtro se aplica en
        # stock.quant._get_gather_domain.
        if self.sale_line_id and not strict:
            locations = self.company_id.demand_location_ids
            if locations:
                self = self.with_context(demand_reserve_location_ids=locations.ids)
        return super()._update_reserved_quantity_vals(need, location_id, lot_id, package_id, owner_id, strict)

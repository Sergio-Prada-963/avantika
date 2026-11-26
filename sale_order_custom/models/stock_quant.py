# -*- coding: utf-8 -*-
from odoo import models
from odoo.fields import Domain


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    def _get_gather_domain(self, product_id, location_id, lot_id=None, package_id=None, owner_id=None, strict=False):
        domain = super()._get_gather_domain(product_id, location_id, lot_id, package_id, owner_id, strict)
        # Lo pone stock.move._update_reserved_quantity_vals para los
        # movimientos de venta: solo se reserva de esas ubicaciones (y sus
        # hijas). En modo estricto la ubicación ya viene fijada, no se toca.
        location_ids = self.env.context.get('demand_reserve_location_ids')
        if location_ids and not strict:
            domain = Domain.AND([domain, Domain('location_id', 'child_of', location_ids)])
        return domain

# -*- coding: utf-8 -*-
from odoo import models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        moves._reserve_for_sale_demand()
        return moves

    def _reserve_for_sale_demand(self):
        """Al validar una recepción de una compra vinculada a una línea de
        venta (sale_line_id), reserva lo recibido para las salidas pendientes
        de esa venta antes de que Odoo reparta el stock nuevo entre las demás
        entregas (stock.picking._action_done -> _trigger_assign). Solo se
        reserva hasta lo que entró en esta recepción."""
        receipts = self.filtered(
            lambda m: m.state == 'done'
            and m.location_id.usage == 'supplier'
            and m.purchase_line_id.sale_line_id
        )
        for receipt in receipts:
            product_uom = receipt.product_id.uom_id
            received = receipt.product_uom._compute_quantity(receipt.quantity, product_uom)
            sale_moves = receipt.purchase_line_id._get_sale_demand_moves(receipt.location_dest_id).filtered(
                lambda m: m.state in ('confirmed', 'partially_available')
                and not m.move_orig_ids
                and not m.picked
            )
            for sale_move in sale_moves.sorted(lambda m: (m.date, m.id)):
                if product_uom.compare(received, 0) <= 0:
                    break
                sale_move = sale_move.with_company(sale_move.company_id)
                reserved_before = sale_move.product_uom._compute_quantity(sale_move.quantity, product_uom)
                missing = sale_move.product_qty - reserved_before
                to_reserve = min(missing, received)
                if product_uom.compare(to_reserve, 0) <= 0:
                    continue
                sale_move._action_assign(
                    force_qty=product_uom._compute_quantity(to_reserve, sale_move.product_uom))
                # force_qty marca 'assigned' aunque solo se reserve una parte.
                sale_move._recompute_state()
                reserved_after = sale_move.product_uom._compute_quantity(sale_move.quantity, product_uom)
                received -= reserved_after - reserved_before

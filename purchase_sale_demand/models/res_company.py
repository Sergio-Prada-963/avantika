# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    indicador_verde = fields.Integer(
        string="Indicador Verde (días)",
        default=3,
        help="Límite de días de diferencia entre la fecha de la orden de "
             "venta y hoy para mostrar el indicador en verde. Rango: de 0 "
             "hasta este valor.",
    )
    indicador_amarillo = fields.Integer(
        string="Indicador Amarillo (días)",
        default=10,
        help="Límite de días para el indicador amarillo. Rango: desde "
             "(Indicador Verde + 1) hasta este valor.",
    )
    indicador_rojo = fields.Integer(
        string="Indicador Rojo (días)",
        default=18,
        help="Límite de días para el indicador rojo. Rango: desde "
             "(Indicador Amarillo + 1) hasta este valor.",
    )
    indicador_negro = fields.Integer(
        string="Indicador Negro (días)",
        default=25,
        help="Límite de días para el indicador negro. Rango: desde "
             "(Indicador Rojo + 1) en adelante (sin límite superior).",
    )
    # demand_location_ids se define en sale_order_custom (también lo usan la
    # reserva de las entregas y el widget de existencias).

    def write(self, vals):
        res = super().write(vals)
        if 'demand_location_ids' in vals:
            # qty_to_purchase es almacenado y depende del disponible, que se
            # calcula con estas ubicaciones: al cambiarlas hay que recalcular
            # las líneas que siguen compitiendo por stock.
            # El disponible no es almacenado: se invalida su caché para que
            # el recálculo no use el valor de las ubicaciones anteriores.
            SaleLine = self.env['sale.order.line']
            SaleLine.invalidate_model(['product_qty_available'])
            lines = SaleLine.search([
                ('display_type', '=', False),
                ('order_id.state', '=', 'sale'),
                ('already_purchased', '=', False),
            ])
            self.env.add_to_compute(lines._fields['qty_to_purchase'], lines)
        return res

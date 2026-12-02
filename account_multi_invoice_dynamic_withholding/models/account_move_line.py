# -*- coding: utf-8 -*-
from odoo import fields, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    dynamic_source_move_id = fields.Many2one(
        'account.move', string='Factura de la Contrapartida', copy=False, readonly=True,
        help="En un pago multifactura con una contrapartida por factura, la "
             "factura con la que se debe conciliar esta línea.")

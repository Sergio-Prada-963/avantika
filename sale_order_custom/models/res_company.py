# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    aiu_administracion_product_id = fields.Many2one(
        "product.product", string="Producto de Administración (AIU)")
    aiu_imprevistos_product_id = fields.Many2one(
        "product.product", string="Producto de Imprevistos (AIU)")
    aiu_utilidades_product_id = fields.Many2one(
        "product.product", string="Producto de Utilidades (AIU)")

    sale_invoice_indicador_verde = fields.Integer(
        string="Indicador Verde (días desde la entrega)", default=7,
        help="En 'Pendientes por facturar': verde hasta este número de días "
             "desde la última entrega.")
    sale_invoice_indicador_amarillo = fields.Integer(
        string="Indicador Amarillo (días desde la entrega)", default=15,
        help="Amarillo desde (Verde + 1) hasta este número de días.")
    sale_invoice_indicador_rojo = fields.Integer(
        string="Indicador Rojo (días desde la entrega)", default=30,
        help="Rojo desde (Amarillo + 1) hasta este número de días; más de "
             "esto es negro.")

    # Se configura en Compras > Ajustes (purchase_sale_demand), pero vive
    # aquí porque también lo usan la reserva de las entregas de venta y el
    # widget de existencias de este módulo.
    demand_location_ids = fields.Many2many(
        'stock.location',
        'res_company_demand_location_rel',
        'company_id', 'location_id',
        string="Ubicaciones para Compra por Demanda",
        domain="[('usage', '=', 'internal')]",
        help="Ubicaciones internas (y sus sub-ubicaciones) cuyas existencias "
             "se tienen en cuenta para la Cantidad Disponible, cuánto hay que "
             "comprar, las reservas de las entregas de venta y los widgets de "
             "existencias. Si se deja vacío se usan todas las ubicaciones "
             "internas.",
    )

    def _get_demand_location_domain(self, field_name='location_id'):
        """Dominio que limita `field_name` a las ubicaciones configuradas
        (y sus hijas) de las compañías de `self`; vacío si no hay ninguna."""
        locations = self.demand_location_ids
        return [(field_name, 'child_of', locations.ids)] if locations else []

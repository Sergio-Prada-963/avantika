# -*- coding: utf-8 -*-
from odoo import api, fields, models

# Separador poco común, para no chocar con nombres de ubicación que puedan
# traer comas, guiones, etc. (ej. "WH/Stock", "Almacen - Principal").
LOCATION_QTY_SEPARATOR = "¦"

MOVE_INDICATOR_SELECTION = [
    ('verde', "Verde"),
    ('amarillo', "Amarillo"),
    ('rojo', "Rojo"),
    ('negro', "Negro"),
]

# Mismo dominio que usa la acción "Movimientos Pendientes" (ver
# views/stock_move_pending_views.xml): se repite aquí porque el cron y el
# dashboard necesitan buscar sobre stock.move en Python, no en la vista.
PENDING_MOVE_DOMAIN = [
    '&', '&',
    ('location_id.usage', 'in', ('internal', 'transit')),
    ('location_dest_id.usage', 'not in', ('internal', 'transit')),
    ('state', 'not in', ['done', 'cancel']),
]


class StockMove(models.Model):
    _inherit = 'stock.move'

    move_indicator = fields.Selection(
        MOVE_INDICATOR_SELECTION,
        string="Indicador de Atraso",
        compute='_compute_move_indicator',
        store=True,
        help="Semáforo según los días de atraso entre la fecha límite "
             "(date_deadline) y hoy, comparado contra los umbrales "
             "configurados en Inventario > Configuración > Ajustes. Se "
             "recalcula al cambiar la fecha límite o la configuración, y "
             "todos los días vía la acción planificada (solo para "
             "movimientos pendientes).",
    )
    move_indicator_days = fields.Integer(
        string="Días de Atraso",
        compute='_compute_move_indicator',
        store=True,
        aggregator=None,
        help="Días de atraso respecto a la fecha límite (negativo si la "
             "fecha límite todavía no llega); es el número que se muestra "
             "en la primera columna, coloreado según move_indicator.",
    )

    @api.depends(
        'date_deadline',
        'company_id.stock_move_indicador_verde',
        'company_id.stock_move_indicador_amarillo',
        'company_id.stock_move_indicador_rojo',
        'company_id.stock_move_indicador_negro',
    )
    def _compute_move_indicator(self):
        today = fields.Date.context_today(self)
        for move in self:
            if not move.date_deadline:
                move.move_indicator = False
                move.move_indicator_days = 0
                continue

            days = (today - move.date_deadline.date()).days
            company = move.company_id or self.env.company

            if days <= company.stock_move_indicador_verde:
                indicator = 'verde'
            elif days <= company.stock_move_indicador_amarillo:
                indicator = 'amarillo'
            elif days <= company.stock_move_indicador_rojo:
                indicator = 'rojo'
            else:
                indicator = 'negro'
            move.move_indicator = indicator
            move.move_indicator_days = days

    @api.model
    def _cron_recompute_move_indicator(self):
        moves = self.search(PENDING_MOVE_DOMAIN)
        moves._compute_move_indicator()

    @api.model
    def retrieve_move_dashboard(self, domain=None):
        """Cantidad de movimientos pendientes agrupados por
        `move_indicator`, para las cajas de resumen sobre el listado de
        Movimientos Pendientes.

        `domain` es el dominio actual y completo de la vista (ya incluye el
        domain base de la acción más los filtros/búsqueda que el usuario
        tenga aplicados), para que las cajas cuenten exactamente los
        registros que se están viendo en ese momento."""
        domain = domain or []
        groups = self._read_group(domain, ['move_indicator'], ['__count'])
        counts = {key: 0 for key, _label in self._fields['move_indicator'].selection}
        for indicator, count in groups:
            if indicator:
                counts[indicator] = count
        return counts

    availability_status = fields.Selection(
        [
            ('disponible', "Disponible"),
            ('parcial', "Disponible parcial"),
            ('no_disponible', "No disponible"),
        ],
        string="Disponibilidad inventario",
        compute='_compute_availability_status',
        help="Suma lo disponible del producto (existencias menos lo "
             "reservado; no cuenta lo que está en camino) en todas las "
             "ubicaciones configuradas en Ajustes (y sus sububicaciones; "
             "vacío = todas las internas), sin importar de qué bodega sale "
             "el movimiento. Si la suma cubre lo que le falta al movimiento: "
             "Disponible; si cubre una parte: Disponible parcial; si no hay "
             "nada: No disponible.",
    )

    @api.depends('product_id.qty_available', 'product_uom_qty', 'quantity')
    def _compute_availability_status(self):
        # Mismo disparador que _compute_product_location_qty_display.
        free_by_company_product = {}
        for company in (self.company_id or self.env.company):
            moves = self.filtered(lambda m: (m.company_id or self.env.company) == company and m.product_id)
            if not moves:
                continue
            domain = [
                ('product_id', 'in', moves.product_id.ids),
                ('location_id.usage', '=', 'internal'),
            ]
            locations = company.stock_move_display_location_ids
            if locations:
                domain.append(('location_id', 'child_of', locations.ids))
            groups = self.env['stock.quant']._read_group(
                domain, ['product_id'], ['quantity:sum', 'reserved_quantity:sum'])
            for product, quantity, reserved in groups:
                free_by_company_product[(company.id, product.id)] = max(quantity - reserved, 0.0)

        for move in self:
            if not move.product_id:
                move.availability_status = False
                continue
            company = move.company_id or self.env.company
            product_uom = move.product_id.uom_id
            # Lo que ya está reservado para este mismo movimiento ya lo cubre;
            # solo se evalúa lo que le falta.
            needed = move.product_uom._compute_quantity(
                move.product_uom_qty - move.quantity, product_uom)
            free = free_by_company_product.get((company.id, move.product_id.id), 0.0)
            if product_uom.compare(needed, 0) <= 0 or product_uom.compare(free, needed) >= 0:
                move.availability_status = 'disponible'
            elif product_uom.compare(free, 0) > 0:
                move.availability_status = 'parcial'
            else:
                move.availability_status = 'no_disponible'

    purchase_order_ids = fields.Many2many(
        'purchase.order',
        string="Compra",
        compute='_compute_purchase_order_info',
        help="Órdenes de compra vinculadas a la línea de venta de este "
             "movimiento: por 'Compra por Demanda' (purchase_sale_demand) o "
             "por el abastecimiento nativo (Comprar + Bajo pedido).",
    )
    purchase_order_state = fields.Selection(
        selection=lambda self: self.env['purchase.order']._fields['state'].selection,
        string="Estado de la Compra",
        compute='_compute_purchase_order_info',
        help="Estado de la compra vinculada. Si hay varias con estados "
             "distintos, se muestra el menos avanzado (sin contar las "
             "canceladas, salvo que todas lo estén).",
    )

    def _get_linked_purchase_lines(self):
        """Líneas de compra vinculadas a cada movimiento: {move.id: lines}."""
        PurchaseLine = self.env['purchase.order.line']
        result = {move.id: PurchaseLine for move in self}

        sale_moves = self.filtered('sale_line_id')
        if sale_moves and 'sale_line_id' in PurchaseLine._fields:
            by_sale_line = {}
            for line in PurchaseLine.search([('sale_line_id', 'in', sale_moves.sale_line_id.ids)]):
                by_sale_line.setdefault(line.sale_line_id.id, PurchaseLine)
                by_sale_line[line.sale_line_id.id] |= line
            for move in sale_moves:
                result[move.id] |= by_sale_line.get(move.sale_line_id.id, PurchaseLine)

        for move in self:
            # Cadena de abastecimiento hacia atrás (entrega <- picking <- recepción).
            chain = move
            to_visit = move.move_orig_ids
            while to_visit:
                chain |= to_visit
                to_visit = to_visit.move_orig_ids - chain
            result[move.id] |= chain.purchase_line_id
            result[move.id] |= PurchaseLine.search([('move_dest_ids', 'in', chain.ids)])
        return result

    def _compute_purchase_order_info(self):
        states = [key for key, _label in self.env['purchase.order']._fields['state'].selection]
        linked = self._get_linked_purchase_lines()
        for move in self:
            orders = linked[move.id].order_id
            move.purchase_order_ids = orders
            active = orders.filtered(lambda o: o.state != 'cancel') or orders
            move.purchase_order_state = min(active.mapped('state'), key=states.index) if active else False

    product_location_qty_display = fields.Char(
        string="Disponibilidad por Ubicación",
        compute='_compute_product_location_qty_display',
        help="Lista de 'Ubicación - Cantidad' con las existencias actuales "
             "del producto de este movimiento, en las ubicaciones internas "
             "donde haya algo (positivo o negativo); si en Ajustes se "
             "configuraron ubicaciones, solo esas y sus sububicaciones. La "
             "muestra el widget product_location_qty_tags como etiquetas.",
    )

    @api.depends('product_id.qty_available')
    def _compute_product_location_qty_display(self):
        # Se depende de product_id.qty_available solo como disparador (es
        # el campo que Odoo invalida cada vez que cambia algo en
        # stock.quant/stock.move): el valor en sí se arma aparte, agregando
        # directamente los quants del producto.
        for move in self:
            if not move.product_id:
                move.product_location_qty_display = False
                continue
            domain = [
                ('product_id', '=', move.product_id.id),
                ('location_id.usage', '=', 'internal'),
                ('quantity', '!=', 0),
            ]
            # Si en Ajustes se eligieron ubicaciones, solo se muestran esas
            # (y sus sububicaciones); vacío = todas las internas.
            locations = (move.company_id or self.env.company).stock_move_display_location_ids
            if locations:
                domain.append(('location_id', 'child_of', locations.ids))
            quants = self.env['stock.quant'].search(domain)
            uom = move.product_id.uom_id
            parts = [
                "%s - %s" % (quant.location_id.display_name, uom.round(quant.quantity))
                for quant in quants.sorted(key=lambda q: q.location_id.display_name)
            ]
            move.product_location_qty_display = LOCATION_QTY_SEPARATOR.join(parts)

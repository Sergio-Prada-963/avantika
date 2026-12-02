# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class InvalidWithholdingTax(UserError):
    """Impuesto que no se puede usar como retención en el pago; `taxes` son
    los que hay que quitar de la fila."""

    def __init__(self, message, taxes):
        super().__init__(message)
        self.taxes = taxes


class AccountPaymentRegisterInvoiceLine(models.TransientModel):
    _name = 'account.payment.register.invoice.line'
    _description = 'Factura incluida en el registro de pago multifactura'
    _order = 'invoice_date_due, id'

    register_id = fields.Many2one(
        'account.payment.register', required=True, ondelete='cascade')
    # NOT readonly: the web client omits readonly fields from the vals it
    # sends on the wizard's first real save (everything before that runs in
    # a virtual onchange record), which made every row arrive at the server
    # without move_id and get silently dropped by create() below. It's not
    # user-editable anyway since the column is hidden (column_invisible="1"
    # in the view).
    move_id = fields.Many2one('account.move', required=True, ondelete='cascade')
    name = fields.Char(related='move_id.name', string='Número')
    partner_id = fields.Many2one(related='move_id.partner_id', string='Tercero', store=True)
    commercial_partner_id = fields.Many2one(
        related='move_id.commercial_partner_id', string='Empresa', store=True)
    invoice_date_due = fields.Date(related='move_id.invoice_date_due', string='Fecha Vencimiento')
    currency_id = fields.Many2one(related='move_id.currency_id')
    amount_untaxed = fields.Monetary(
        related='move_id.amount_untaxed', string='Valor sin Impuesto', currency_field='currency_id')
    withholding_base = fields.Monetary(
        string='Base Retención', currency_field='currency_id',
        compute='_compute_withholding_base', inverse='_inverse_withholding_base',
        store=True, readonly=False,
        help="Base sobre la que se calculan las retenciones agregadas en este "
             "pago (ReteFuente, ReteICA, estampillas...). Por defecto es el "
             "valor sin impuesto de la factura; en facturas de saldo inicial "
             "sin IVA separado se debe digitar la base real.")
    withholding_base_is_manual = fields.Boolean(copy=False)
    vat_amount = fields.Monetary(
        string='IVA', currency_field='currency_id',
        compute='_compute_vat_amount', inverse='_inverse_vat_amount',
        store=True, readonly=False,
        help="IVA de la factura sobre el que se calcula la ReteIVA agregada "
             "(15 % del IVA). Por defecto es el IVA contabilizado en la "
             "factura; si es 0 no se calcula ReteIVA.")
    vat_amount_is_manual = fields.Boolean(copy=False)
    # Compute propio (no el de vat_amount): al guardar el asistente el cliente
    # envía vat_amount y Odoo protege TODOS los campos de ese mismo compute,
    # así que has_invoice_vat quedaba en False en facturas que sí tienen IVA.
    has_invoice_vat = fields.Boolean(compute='_compute_has_invoice_vat', store=True)
    withholding_base_needs_check = fields.Boolean(
        compute='_compute_withholding_base_needs_check',
        help="La factura no tiene IVA separado y la base sigue siendo el valor "
             "sin impuesto: puede incluir el IVA (factura de saldo inicial).")
    amount_total = fields.Monetary(
        compute='_compute_amounts', string='Total', currency_field='currency_id',
        help="Total de la factura menos las retenciones agregadas en este "
             "pago. La factura nunca se modifica: cada retención agregada se "
             "contabiliza como una línea aparte en el asiento del pago.")
    amount_residual = fields.Monetary(
        compute='_compute_amounts', string='Cantidad por Pagar', currency_field='currency_id',
        help="Saldo de la factura menos las retenciones agregadas en este "
             "pago: lo que efectivamente debe entrar/salir por banco o caja.")
    allowed_tax_ids = fields.Many2many(
        'account.tax', compute='_compute_allowed_tax_ids',
        relation='account_payment_register_invoice_line_allowed_tax_rel',
        column1='invoice_line_id', column2='tax_id')
    # Solo las retenciones que el usuario agrega en el pago: arranca vacío
    # (no se precargan el IVA ni la autorretención de la factura).
    tax_ids = fields.Many2many(
        'account.tax', string='Impuestos',
        relation='account_payment_register_invoice_line_tax_rel',
        column1='invoice_line_id', column2='tax_id',
        domain="[('id', 'in', allowed_tax_ids)]")
    importe_is_manual = fields.Boolean(copy=False)
    importe = fields.Monetary(
        string='Importe', currency_field='currency_id',
        compute='_compute_importe', inverse='_inverse_importe',
        store=True, readonly=False,
        help="Cuánto se le va a abonar a esta factura en este pago. Con "
             "'Agrupar Pagos' activo se puede editar (nunca por encima de la "
             "Cantidad por Pagar); si no, siempre es igual a la Cantidad por "
             "Pagar completa.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        # The list widget's "editable" mode can submit a blank row (e.g. via
        # keyboard navigation past the last cell) even with create="0" on the
        # field/list. A row without move_id is never something our own code
        # produces on purpose, so drop it instead of hitting the DB's NOT
        # NULL constraint.
        vals_list = [vals for vals in vals_list if vals.get('move_id')]
        if not vals_list:
            return self.browse()
        return super().create(vals_list)

    @api.depends('move_id')
    def _compute_allowed_tax_ids(self):
        for line in self:
            move = line.move_id
            if not move:
                line.allowed_tax_ids = self.env['account.tax']
                continue
            candidates = self.env['account.tax']._get_withholding_candidate_taxes(
                company=move.company_id, move_type=move.move_type,
            )
            # Los impuestos que ya trae la factura no se ofrecen: no generarían
            # retención en el pago (ver _get_added_taxes).
            line.allowed_tax_ids = candidates - move.invoice_line_ids.tax_ids

    @api.depends('move_id')
    def _compute_withholding_base(self):
        for line in self:
            if line.withholding_base_is_manual:
                continue
            line.withholding_base = line.move_id.amount_untaxed

    @api.depends('has_invoice_vat', 'withholding_base', 'move_id.amount_untaxed')
    def _compute_withholding_base_needs_check(self):
        # Se compara contra el valor sin impuesto (y no contra la marca de
        # "editada a mano", que solo se guarda al crear el pago) para que el
        # aviso desaparezca apenas el usuario digita otra base.
        for line in self:
            line.withholding_base_needs_check = bool(
                line.move_id and not line.has_invoice_vat
                and line.currency_id.compare_amounts(line.withholding_base, line.move_id.amount_untaxed) == 0
            )

    def _inverse_withholding_base(self):
        for line in self:
            line.withholding_base_is_manual = True

    def _get_invoice_vat_lines(self):
        self.ensure_one()
        return self.move_id.line_ids.filtered(
            lambda l: l.tax_line_id and self.env['account.tax']._is_vat_tax(l.tax_line_id))

    @api.depends('move_id')
    def _compute_has_invoice_vat(self):
        for line in self:
            line.has_invoice_vat = bool(line._get_invoice_vat_lines())

    @api.depends('move_id')
    def _compute_vat_amount(self):
        for line in self:
            if line.vat_amount_is_manual:
                continue
            line.vat_amount = abs(sum(line._get_invoice_vat_lines().mapped('amount_currency')))

    def _inverse_vat_amount(self):
        for line in self:
            line.vat_amount_is_manual = True

    @api.depends('tax_ids', 'withholding_base', 'vat_amount',
                 'move_id.amount_total', 'move_id.amount_residual')
    def _compute_amounts(self):
        # No se recalculan los impuestos de la factura (eso daba totales
        # errados en facturas con IVA distinto por línea): se parte de sus
        # valores reales y solo se restan las retenciones agregadas.
        for line in self:
            move = line.move_id
            if not move:
                line.amount_total = 0.0
                line.amount_residual = 0.0
                continue
            try:
                withheld = line._get_added_tax_magnitude()
            except UserError:
                withheld = 0.0
            line.amount_total = move.amount_total - withheld
            line.amount_residual = move.amount_residual - withheld

    @api.depends('amount_residual', 'register_id.group_payment')
    def _compute_importe(self):
        for line in self:
            if not line.register_id.group_payment or not line.importe_is_manual:
                line.importe = line.amount_residual

    def _inverse_importe(self):
        for line in self:
            line.importe_is_manual = True

    @api.constrains('importe')
    def _check_importe(self):
        for line in self:
            if line.currency_id.compare_amounts(line.importe, 0) < 0:
                raise UserError(_(
                    "El importe de %s no puede ser negativo."
                ) % line.move_id.display_name)
            if line.currency_id.compare_amounts(line.importe, line.amount_residual) > 0:
                raise UserError(_(
                    "El importe de %(move)s (%(importe)s) no puede superar lo que "
                    "esa factura debe (%(residual)s)."
                ) % {
                    'move': line.move_id.display_name,
                    'importe': line.importe,
                    'residual': line.amount_residual,
                })

    def _get_added_taxes(self):
        """Impuestos elegidos en el wizard que no estaban ya en la factura --
        los únicos que deben generar una línea de retención en el asiento del
        pago (un impuesto que ya estaba en la factura no se debe duplicar)."""
        self.ensure_one()
        # _origin: dentro de un onchange la fila es un registro nuevo y sus
        # impuestos vienen envueltos en NewId, así que la resta directa
        # marcaba como "agregados" los impuestos que ya tenía la factura.
        return self.tax_ids._origin - self.move_id._origin.invoice_line_ids.tax_ids

    def _get_proration(self):
        """Fracción de la factura que se paga en este pago (abono parcial en
        un pago agrupado): las retenciones agregadas se prorratean con ella."""
        self.ensure_one()
        if not self.amount_residual:
            return 0.0
        return min(self.importe / self.amount_residual, 1.0)

    def _get_added_tax_magnitude(self, proration=1.0):
        """Valor total (positivo) retenido por los impuestos agregados."""
        self.ensure_one()
        return -sum(added['amount_currency'] for added in self._get_added_tax_amounts(proration))

    def _get_added_tax_amounts(self, proration=1.0):
        """Para cada impuesto agregado (ver `_get_added_taxes`) calcula el
        monto y la cuenta contable con el motor de impuestos de Odoo:

        - ReteIVA: porcentaje de ReteIVA (15 % por defecto) sobre `vat_amount`;
          si la fila no tiene IVA no se calcula.
        - Demás (ReteFuente, ReteICA, estampillas...): sobre `withholding_base`.

        `proration` prorratea según la fracción de la factura que se paga
        ahora. El signo es el "signo factura": negativo para una retención.
        Una autorretención (líneas que suman 0) se deja pasar; un impuesto
        cuyo valor neto sea positivo se rechaza, porque sumaría en vez de
        restar.

        :return: lista de dicts {'tax', 'account', 'amount_currency'}.
        """
        self.ensure_one()
        added_taxes = self._get_added_taxes()
        if not added_taxes:
            return []

        move = self.move_id
        AccountTax = self.env['account.tax']
        reteiva_taxes = added_taxes.filtered(lambda t: t._is_reteiva_tax())
        if len(reteiva_taxes) > 1:
            raise InvalidWithholdingTax(_(
                "En la factura %(move)s se agregaron varios impuestos de ReteIVA "
                "(%(taxes)s). Agregue solo uno: la ReteIVA se calcula sobre el IVA "
                "total de la factura (columna IVA).",
                move=move.display_name, taxes=', '.join(reteiva_taxes.mapped('name')),
            ), reteiva_taxes[1:])

        results = []
        for tax in added_taxes:
            if tax in reteiva_taxes:
                if move.currency_id.is_zero(self.vat_amount):
                    continue
                if tax.amount_type != 'percent' or not tax.amount:
                    raise UserError(_(
                        "El impuesto de ReteIVA '%s' debe ser de tipo porcentaje y "
                        "tener una tarifa distinta de 0.", tax.name))
                # La tarifa de la ReteIVA (ej. -2,85 %) es sobre la base, no
                # sobre el IVA: se usa una base equivalente para que el motor
                # dé exactamente el porcentaje de ReteIVA sobre el IVA.
                base = self.vat_amount * AccountTax._get_reteiva_vat_percent() / abs(tax.amount)
            else:
                base = self.withholding_base
            base_line = AccountTax._prepare_base_line_for_taxes_computation(
                None, tax_ids=tax, price_unit=base, quantity=1.0,
                currency_id=move.currency_id,
            )
            AccountTax._add_tax_details_in_base_line(base_line, move.company_id)
            AccountTax._round_base_lines_tax_details([base_line], move.company_id)
            AccountTax._add_accounting_data_to_base_line_tax_details(base_line, move.company_id)
            tax_results = []
            for tax_data in base_line['tax_details']['taxes_data']:
                for tax_rep_data in tax_data['tax_reps_data']:
                    if not tax_rep_data['account']:
                        raise UserError(_(
                            "El impuesto '%s' no tiene una cuenta contable configurada "
                            "en su distribución de impuestos, así que no se puede usar "
                            "como retención dinámica en este pago. Configúrele una "
                            "cuenta en Contabilidad > Configuración > Impuestos."
                        ) % tax.name)
                    tax_results.append({
                        'tax': tax,
                        'account': tax_rep_data['account'],
                        'amount_currency': tax_rep_data['tax_amount_currency'] * proration,
                    })
            net = sum(r['amount_currency'] for r in tax_results)
            if move.currency_id.compare_amounts(net, 0) > 0:
                raise InvalidWithholdingTax(_(
                    "El impuesto '%(tax)s' tiene tarifa positiva (%(amount)s %%), así que "
                    "sumaría al total en vez de restarlo. Una retención debe tener tarifa "
                    "negativa: corrija el impuesto en Contabilidad > Configuración > "
                    "Impuestos.",
                    tax=tax.name, amount=tax.amount,
                ), tax)
            results += tax_results
        return results

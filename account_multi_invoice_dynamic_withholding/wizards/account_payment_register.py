# -*- coding: utf-8 -*-
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError

from .account_payment_register_invoice_line import InvalidWithholdingTax

RECEIVABLE_PAYABLE_TYPES = ('asset_receivable', 'liability_payable')


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    withholding_invoice_ids = fields.One2many(
        'account.payment.register.invoice.line', 'register_id', string='Facturas')
    withholding_invoice_move_ids = fields.Many2many(
        'account.move', compute='_compute_withholding_helper_fields')
    withholding_partner_id = fields.Many2one(
        'res.partner', compute='_compute_withholding_helper_fields')
    add_move_id = fields.Many2one(
        'account.move', string='Agregar Factura',
        # Solo facturas (nunca notas crédito), y del tipo que corresponde al
        # lado del wizard en el que se abrió: si es un pago a un cliente, solo
        # facturas de cliente; si es a un proveedor, solo facturas de proveedor.
        # Se filtra por empresa principal para ofrecer también las facturas
        # emitidas a sus sedes o direcciones hijas.
        domain="[('id', 'not in', withholding_invoice_move_ids), "
               "('commercial_partner_id', '=', withholding_partner_id), "
               "('move_type', '=', 'out_invoice' if partner_type == 'customer' else 'in_invoice'), "
               "('state', '=', 'posted'), "
               "('payment_state', 'not in', ('paid', 'reversed', 'in_payment'))]")

    withholding_warning = fields.Char(compute='_compute_withholding_warning')
    withholding_amount = fields.Monetary(
        string='Total Retenciones', currency_field='currency_id',
        compute='_compute_withholding_amount',
        help="Suma de las retenciones agregadas en las facturas incluidas.")
    withholding_net_amount = fields.Monetary(
        string='Neto en Banco/Caja', currency_field='currency_id',
        compute='_compute_withholding_amount',
        help="Lo que efectivamente entra o sale por banco/caja: el importe del "
             "pago menos las retenciones agregadas.")

    @api.depends('withholding_invoice_ids.tax_ids', 'withholding_invoice_ids.withholding_base_needs_check')
    def _compute_withholding_warning(self):
        for register in self:
            rows = register.withholding_invoice_ids.filtered(
                lambda r: r._get_added_taxes() and r.withholding_base_needs_check)
            register.withholding_warning = _(
                "%s no tiene(n) IVA separado (por ejemplo, saldo inicial): confirme la "
                "Base Retención y el IVA de la fila antes de registrar el pago.",
                ', '.join(rows.move_id.mapped('name')),
            ) if rows else False

    @api.depends('withholding_invoice_ids.importe', 'withholding_invoice_ids.tax_ids',
                 'withholding_invoice_ids.withholding_base', 'withholding_invoice_ids.vat_amount',
                 'amount', 'group_payment')
    def _compute_withholding_amount(self):
        for register in self:
            total = 0.0
            if register.withholding_invoice_ids:
                try:
                    total = sum(
                        row._get_added_tax_magnitude(register._get_row_proration(row))
                        for row in register._get_rows_to_pay()
                    )
                except UserError:
                    total = 0.0
            register.withholding_amount = total
            register.withholding_net_amount = register.amount - total

    @api.depends('can_edit_wizard', 'amount', 'installments_mode', 'group_payment',
                 'withholding_invoice_ids.importe', 'withholding_invoice_ids.tax_ids',
                 'withholding_invoice_ids.withholding_base', 'withholding_invoice_ids.vat_amount')
    def _compute_payment_difference(self):
        # EXTENDS account: con filas de facturas la diferencia es contra lo que
        # suman las filas (importe + retenciones agregadas), no contra el saldo
        # completo de las facturas; así un abono parcial no cuenta como
        # diferencia y una diferencia real se puede cerrar junto con las
        # retenciones.
        super()._compute_payment_difference()
        for wizard in self:
            if not (wizard.payment_date and wizard._uses_withholding_rows()):
                continue
            try:
                total = wizard._compute_total_amount_to_pay()
            except UserError:
                continue
            wizard.payment_difference = total - wizard.amount

    def _uses_withholding_rows(self):
        self.ensure_one()
        return bool(self.can_edit_wizard and self.group_payment and self.withholding_invoice_ids
                    and not self.early_payment_discount_mode)

    @api.depends('withholding_invoice_ids.move_id')
    def _compute_withholding_helper_fields(self):
        for register in self:
            register.withholding_invoice_move_ids = register.withholding_invoice_ids.move_id
            register.withholding_partner_id = (
                register.withholding_invoice_ids[:1].move_id.commercial_partner_id
                or register.partner_id.commercial_partner_id
            )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'withholding_invoice_ids' not in fields_list:
            return res

        # Facturas de varias empresas: se permiten (como el estándar, un pago
        # por empresa); solo se bloquea al crear si se pide agrupar en un mismo
        # pago facturas de empresas distintas (ver _check_withholding_partners).
        line_ids = self._extract_ids_from_command(res.get('line_ids'))
        moves = self.env['account.move.line'].browse(line_ids).move_id
        res['withholding_invoice_ids'] = [Command.create({'move_id': move.id}) for move in moves]
        return res

    @staticmethod
    def _extract_ids_from_command(commands):
        ids = []
        for command in commands or []:
            if command[0] == Command.SET:
                ids.extend(command[2])
            elif command[0] == Command.LINK:
                ids.append(command[1])
        return ids

    @api.onchange('add_move_id')
    def _onchange_add_move_id(self):
        for register in self:
            move = register.add_move_id
            if not move:
                continue
            register.add_move_id = False

            if move.id in register.withholding_invoice_ids.move_id.ids:
                continue
            if (register.withholding_invoice_ids
                    and move.commercial_partner_id != register.withholding_invoice_ids[0].move_id.commercial_partner_id):
                return {'warning': {
                    'title': _("Tercero distinto"),
                    'message': _(
                        "Todas las facturas del pago deben ser del mismo tercero. "
                        "%(move)s pertenece a %(partner)s.",
                        move=move.display_name, partner=move.commercial_partner_id.display_name,
                    ),
                }}
            if move.currency_id != register.currency_id:
                return {'warning': {
                    'title': _("Moneda distinta"),
                    'message': _(
                        "%(move)s está en %(move_currency)s y el pago está en %(payment_currency)s. "
                        "Solo se pueden agregar facturas en la misma moneda del pago.",
                        move=move.display_name, move_currency=move.currency_id.name,
                        payment_currency=register.currency_id.name,
                    ),
                }}
            if move.company_id != register.company_id:
                return {'warning': {
                    'title': _("Compañía distinta"),
                    'message': _(
                        "%(move)s pertenece a la compañía %(move_company)s, distinta a la del "
                        "pago (%(payment_company)s).",
                        move=move.display_name, move_company=move.company_id.name,
                        payment_company=register.company_id.name,
                    ),
                }}

            # Al cambiar line_ids, Odoo recalcula diario, método de pago y
            # "Agrupar pagos" desde cero: se conservan los que el usuario ya
            # había elegido.
            journal = register.journal_id
            payment_method_line = register.payment_method_line_id
            group_payment = register.group_payment
            group_was_choosable = register.can_group_payments

            register.withholding_invoice_ids = [Command.create({'move_id': move.id})]
            register._sync_line_ids_from_withholding_invoices()

            # _origin: dentro del onchange los registros vienen como NewId y la
            # comparación directa siempre daba distinto.
            journal = journal._origin
            if journal and journal in register.available_journal_ids._origin and register.journal_id._origin != journal:
                register.journal_id = journal
                payment_method_line = payment_method_line._origin
                if payment_method_line and payment_method_line in register.available_payment_method_line_ids._origin:
                    register.payment_method_line_id = payment_method_line
            if group_was_choosable and register.can_group_payments and register.group_payment != group_payment:
                register.group_payment = group_payment

    @api.onchange('withholding_invoice_ids')
    def _onchange_withholding_invoice_ids(self):
        for register in self:
            register._sync_line_ids_from_withholding_invoices()

    @api.onchange('withholding_invoice_ids')
    def _onchange_withholding_importe_live(self):
        # En Odoo 19 @api.onchange no acepta rutas con punto
        # ('withholding_invoice_ids.importe'): se escucha el One2many, que se
        # dispara con cualquier cambio en sus filas.
        # Keep `amount` in sync with what will actually be paid -- the sum of
        # each row's `importe` PLUS whatever tax was dynamically added to it
        # -- as the user edits, instead of waiting until confirm. Must be
        # declared on this model (not from the child row's own onchange) --
        # `self` here is reliably the wizard.
        for register in self:
            if not register.withholding_invoice_ids:
                continue
            if not register.can_edit_wizard:
                # Varias empresas (un pago por empresa): el importe de cada
                # pago sale de su lote, el del asistente no se usa.
                continue
            for row in register.withholding_invoice_ids:
                try:
                    row._get_added_tax_amounts()
                except InvalidWithholdingTax as error:
                    # Impuesto no válido como retención (tarifa positiva,
                    # varias ReteIVA): se quita de la fila.
                    row.tax_ids = row.tax_ids._origin - error.taxes
                    return {'warning': {
                        'title': _("Impuesto no válido"),
                        'message': error.args[0],
                    }}
            new_total = register._compute_total_amount_to_pay()
            if register.currency_id.is_zero(register.amount - new_total):
                continue
            # `_compute_amount` silently recomputes `amount` from
            # `source_amount` on its next trigger unless `custom_user_amount`
            # is also set -- both must be written together for the value to
            # actually stick and show up in the form.
            register.custom_user_amount = new_total
            register.amount = new_total

    def _get_rows_to_pay(self):
        """Filas de `withholding_invoice_ids` que efectivamente se van a
        pagar en esta pasada (importe en 0 = se excluye del pago sin
        quitarla de la tabla)."""
        self.ensure_one()
        return self.withholding_invoice_ids.filtered(
            lambda l: l.currency_id.compare_amounts(l.importe, 0) > 0
        )

    def _get_row_proration(self, row):
        """Prorrateo de las retenciones de `row`: solo aplica en pago agrupado
        (sin agrupar, cada factura se paga completa)."""
        self.ensure_one()
        return row._get_proration() if self.group_payment else 1.0

    def _compute_total_amount_to_pay(self):
        """Suma, sobre las filas a pagar, de `importe` + lo retenido por los
        impuestos agregados (prorrateado si el importe es menor a la cantidad
        por pagar de esa factura). Es lo que se aplica a las facturas; lo que
        entra/sale por banco es este valor menos las retenciones."""
        self.ensure_one()
        total = 0.0
        for row in self._get_rows_to_pay():
            total += row.importe + row._get_added_tax_magnitude(self._get_row_proration(row))
        return total

    def _sync_line_ids_from_withholding_invoices(self):
        self.ensure_one()
        moves = self.withholding_invoice_ids.move_id
        lines = moves.line_ids.filtered(
            lambda l: l.account_id.account_type in RECEIVABLE_PAYABLE_TYPES and not l.reconciled
        )
        if not lines:
            # Never blank out line_ids: the native _compute_batches hard-fails
            # ("...without at least one receivable/payable line") the instant
            # line_ids becomes empty. If there's nothing to sync to, leave
            # whatever line_ids already has rather than break the wizard.
            return
        if set(self.line_ids._origin.ids) == set(lines._origin.ids):
            # Nothing actually changed (e.g. this ran because the user only
            # edited `importe`/`tax_ids` on a row, not the set of invoices).
            # Writing the same ids again would still mark `line_ids` as
            # touched, which cascades into a spurious recompute of
            # `can_edit_wizard` (`@api.depends('line_ids')`) and, through it,
            # `group_payment` (`@api.depends('can_edit_wizard')`) -- wiping
            # out the user's manual toggle and, with it, `importe` (which
            # resets to `amount_residual` when `group_payment` is False).
            return
        self.line_ids = [Command.set(lines.ids)]

    def action_create_payments(self):
        for register in self:
            register._check_withholding_partners()
            register._check_withholding_outstanding_account()
        return super().action_create_payments()

    def _check_withholding_partners(self):
        """Facturas de empresas distintas: sin agrupar se crea un pago por
        empresa (como el estándar); agrupadas en un mismo pago no se permite.
        Se compara la empresa principal, así que la factura de una sede cuenta
        como del mismo tercero."""
        self.ensure_one()
        partners = self.withholding_invoice_ids.move_id.commercial_partner_id
        if len(partners) > 1 and self.group_payment:
            raise UserError(_(
                "No se pueden agrupar en un mismo pago facturas de terceros distintos "
                "(%s). Desmarque «Agrupar pagos» para crear un pago por tercero."
            ) % ', '.join(partners.mapped('display_name')))

    def _check_withholding_outstanding_account(self):
        """Sin cuenta de recibos/pagos pendientes en el método de pago, Odoo
        (con Contabilidad completa) crea el pago sin asiento y las retenciones
        agregadas se perderían: se pide configurar el diario."""
        self.ensure_one()
        if self.payment_method_line_id.payment_account_id:
            return
        if self.env['account.move']._get_invoice_in_payment_state() != 'in_payment':
            # Sin Contabilidad completa Odoo usa una cuenta por defecto y
            # siempre genera el asiento.
            return
        raise UserError(_(
            "El método de pago «%(method)s» del diario %(journal)s no tiene cuenta de "
            "%(kind)s pendientes, así que el pago se crearía sin asiento contable. "
            "Configúrela en Contabilidad > Configuración > Diarios > %(journal)s "
            "(pestaña %(tab)s) antes de registrar el pago.",
            method=self.payment_method_line_id.name or '-',
            journal=self.journal_id.display_name,
            kind=_("recibos") if self.payment_type == 'inbound' else _("pagos"),
            tab=_("Pagos entrantes") if self.payment_type == 'inbound' else _("Pagos salientes"),
        ))

    # -------------------------------------------------------------------
    # Líneas dinámicas del asiento (contrapartida por factura + retención
    # por impuesto agregado), sin tocar nunca la factura original.
    # -------------------------------------------------------------------

    def _make_withholding_line_vals(self, row, added_tax):
        """Vals de account.payment.dynamic.line (kind='withholding') para un
        impuesto agregado dinámicamente sobre `row`. El signo depende de la
        dirección del pago: positivo (débito) si es entrante, negativo
        (crédito) si es saliente -- ver el análisis de signos en el plan."""
        self.ensure_one()
        # `amount_currency` viene con "signo factura" (negativo = retención):
        # en un cobro la retención va al débito, en un pago al crédito.
        sign = -1 if self.payment_type == 'inbound' else 1
        amount_currency = added_tax['amount_currency'] * sign
        return Command.create({
            'kind': 'withholding',
            'move_id': row.move_id.id,
            'tax_id': added_tax['tax'].id,
            'account_id': added_tax['account'].id,
            'partner_id': row.move_id.commercial_partner_id.id,
            'currency_id': self.currency_id.id,
            'amount_currency': amount_currency,
            'balance': self.currency_id._convert(
                amount_currency, self.company_id.currency_id, self.company_id, self.payment_date,
            ),
            'name': _("Retención %(tax)s - %(move)s", tax=added_tax['tax'].name, move=row.move_id.name),
        })

    def _make_counterpart_line_vals(self, row, tax_magnitude):
        """Vals de account.payment.dynamic.line (kind='counterpart') para la
        parte de `row` que se concilia contra la factura real: lo que se
        abona en efectivo (`importe`) más lo retenido (`tax_magnitude`), con
        el signo que corresponde para cerrar exactamente esa cuenta
        (crédito/-monto si es entrante, débito/+monto si es saliente)."""
        self.ensure_one()
        receivable_line = self.line_ids.filtered(lambda l: l.move_id == row.move_id)[:1]
        if not receivable_line:
            receivable_line = row.move_id.line_ids.filtered(
                lambda l: l.account_id.account_type in RECEIVABLE_PAYABLE_TYPES and not l.reconciled)[:1]
        if not receivable_line:
            raise UserError(_(
                "No se encontró la cuenta por cobrar/pagar pendiente de %s.", row.move_id.display_name))
        sign = -1 if self.payment_type == 'inbound' else 1
        amount_currency = (row.importe + tax_magnitude) * sign
        return Command.create({
            'kind': 'counterpart',
            'move_id': row.move_id.id,
            'account_id': receivable_line.account_id.id,
            # La línea por cobrar/pagar de la factura siempre está a nombre de
            # la empresa principal (aunque la factura sea de una sede).
            'partner_id': receivable_line.partner_id.id or row.move_id.commercial_partner_id.id,
            'currency_id': self.currency_id.id,
            'amount_currency': amount_currency,
            'balance': self.currency_id._convert(
                amount_currency, self.company_id.currency_id, self.company_id, self.payment_date,
            ),
            'name': row.move_id.payment_reference or row.move_id.name,
        })

    def _create_payment_vals_from_wizard(self, batch_result):
        # EXTENDS account: caso de un único pago (una factura, o varias con
        # group_payment=True). Reparte la contrapartida en una línea por
        # factura y agrega una línea de retención por cada impuesto agregado
        # dinámicamente, sin tocar las facturas. El importe del pago es el que
        # quedó en el asistente: si no cuadra con las filas, la diferencia va
        # a la cuenta de ajuste ("Marcar como totalmente pagado").
        payment_vals = super()._create_payment_vals_from_wizard(batch_result)
        if not self.group_payment:
            return payment_vals

        rows = self._get_rows_to_pay()
        if not rows:
            return payment_vals

        dynamic_line_ids = []
        rows_total = 0.0
        has_withholding = False
        for row in rows:
            added_taxes = row._get_added_tax_amounts(proration=self._get_row_proration(row))
            tax_magnitude = -sum(added['amount_currency'] for added in added_taxes)

            dynamic_line_ids.append(self._make_counterpart_line_vals(row, tax_magnitude))
            for added_tax in added_taxes:
                dynamic_line_ids.append(self._make_withholding_line_vals(row, added_tax))
                has_withholding = True

            rows_total += row.importe + tax_magnitude

        difference = rows_total - self.amount
        if not self.currency_id.is_zero(difference) and not self.early_payment_discount_mode:
            if self.payment_difference_handling != 'reconcile':
                raise UserError(_(
                    "El importe del pago (%(amount)s) no coincide con lo que suman las "
                    "facturas incluidas más sus retenciones (%(total)s). Ajuste el Importe "
                    "de cada factura o elija 'Marcar como totalmente pagado' para llevar la "
                    "diferencia de %(difference)s a la cuenta de ajuste.",
                    amount=self.amount, total=rows_total, difference=difference,
                ))
            if not self.writeoff_account_id:
                raise UserError(_(
                    "Seleccione la cuenta de ajuste para la diferencia de %s.", difference))
            if has_withholding or len(rows) > 1:
                # Con contrapartidas por factura o con retenciones, Odoo no
                # combina su línea de diferencia (la descarta): se reemplaza
                # por una línea dinámica cuyo valor calcula el pago al armar
                # el asiento (ver account.payment._prepare_move_counterpart_lines).
                payment_vals['write_off_line_vals'] = []
                dynamic_line_ids.append(Command.create({
                    'kind': 'writeoff',
                    'account_id': self.writeoff_account_id.id,
                    'partner_id': self.partner_id.id,
                    'currency_id': self.currency_id.id,
                    'name': self.writeoff_label,
                }))

        payment_vals['dynamic_line_ids'] = dynamic_line_ids
        return payment_vals

    def _create_payment_vals_from_batch(self, batch_result):
        # EXTENDS account: caso de un pago por factura (group_payment=False,
        # ya es un pago exclusivo por cada factura). Solo hace falta agregar
        # la(s) línea(s) de retención de esa factura; la contrapartida ya es
        # una sola línea = esa única factura, el comportamiento nativo ya es
        # el correcto.
        payment_vals = super()._create_payment_vals_from_batch(batch_result)
        moves = batch_result['lines'].move_id
        rows = self.withholding_invoice_ids.filtered(lambda l: l.move_id in moves)
        if not rows:
            return payment_vals

        dynamic_line_ids = []
        for row in rows:
            for added_tax in row._get_added_tax_amounts(proration=1.0):
                dynamic_line_ids.append(self._make_withholding_line_vals(row, added_tax))

        if dynamic_line_ids:
            payment_vals['dynamic_line_ids'] = dynamic_line_ids
        return payment_vals

    def _reconcile_payments(self, to_process, edit_mode=False):
        # EXTENDS account: con una contrapartida por factura, cada una se
        # concilia con SU factura. Odoo concilia todo junto por orden de
        # fecha, lo que mandaba un abono parcial a otra factura.
        for vals in to_process:
            payment_lines = vals['payment'].move_id.line_ids.filtered(
                lambda l: l.dynamic_source_move_id and not l.reconciled and l.parent_state == 'posted')
            for payment_line in payment_lines:
                invoice_lines = vals['to_reconcile'].filtered(
                    lambda l: l.move_id == payment_line.dynamic_source_move_id
                    and l.account_id == payment_line.account_id
                    and not l.reconciled)
                if invoice_lines:
                    (payment_line | invoice_lines).reconcile()
        return super()._reconcile_payments(to_process, edit_mode=edit_mode)

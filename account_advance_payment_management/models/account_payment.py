from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    apm_is_advance = fields.Boolean(
        string="¿Es Anticipo?",
        help="Marca este cobro/pago como un anticipo sin factura previa. El "
             "importe se contabilizará en la cuenta de anticipos configurada "
             "en lugar de la cuenta por cobrar/pagar del tercero.",
    )
    apm_advance_account_id = fields.Many2one(
        'account.account',
        string="Cuenta de Anticipo",
        domain="[('company_ids', 'in', company_id), ('reconcile', '=', True), "
               "('account_type', 'in', ('asset_prepayments', 'asset_current', 'liability_current'))]",
        help="Cuenta de pasivo (cliente) o de activo (proveedor) donde se "
             "registrará este anticipo.",
    )
    apm_residual = fields.Monetary(
        string="Anticipo Disponible",
        compute='_compute_apm_residual',
        store=True,
        help="Parte de este anticipo que aún no se ha legalizado/aplicado "
             "contra ninguna factura.",
    )

    @api.depends('apm_advance_account_id', 'apm_is_advance')
    def _compute_destination_account_id(self):
        super()._compute_destination_account_id()
        for payment in self:
            if payment.apm_is_advance and payment.apm_advance_account_id:
                payment.destination_account_id = payment.apm_advance_account_id.id

    @api.model
    def default_get(self, fields_list):
        # Desde los menús de anticipos (default_apm_is_advance) se propone el
        # banco por defecto configurado; el usuario puede cambiarlo después.
        res = super().default_get(fields_list)
        if 'journal_id' in fields_list and res.get('apm_is_advance') and not res.get('journal_id'):
            company = self.env['res.company'].browse(res.get('company_id')) or self.env.company
            journal = company._apm_get_default_payment_journal(res.get('payment_type'))
            if journal:
                res['journal_id'] = journal.id
        return res

    # Sin journal_id en los disparadores: cambiar de banco con la casilla
    # marcada no debe reemplazar el banco ni la cuenta que eligió el usuario.
    @api.onchange('payment_type', 'apm_is_advance', 'partner_id')
    def _onchange_apm_advance_account(self):
        if not self.apm_is_advance:
            return
        company = self.journal_id.company_id or self.company_id
        if self.payment_type == 'inbound':
            self.apm_advance_account_id = (
                self.partner_id.apm_advance_receivable_account_id
                or company.apm_advance_receivable_account_id
            )
        elif self.payment_type == 'outbound':
            self.apm_advance_account_id = (
                self.partner_id.apm_advance_payable_account_id
                or company.apm_advance_payable_account_id
            )
        # El banco elegido se respeta; el configurado solo se propone si el
        # diario actual no sirve para pagos (vacío o que no es banco/caja).
        if self.journal_id.type not in ('bank', 'cash'):
            journal = company._apm_get_default_payment_journal(self.payment_type)
            if journal:
                self.journal_id = journal

    def action_apm_mark_as_advance(self):
        """Convierte en anticipo pagos publicados como pago normal cuya
        contrapartida quedó en una cuenta «Usada para Anticipos», para que
        aparezcan en el menú de anticipos con su disponible."""
        if not self.env.user.has_group('account.group_account_manager'):
            raise AccessError(_("Solo el administrador contable puede marcar pagos como anticipo."))
        marked, skipped = self.browse(), []
        for payment in self:
            if payment.apm_is_advance:
                skipped.append(_("%s: ya es anticipo", payment.display_name))
                continue
            if payment.move_id.state != 'posted':
                skipped.append(_("%s: no está publicado", payment.display_name))
                continue
            advance_lines = payment.move_id.line_ids.filtered(lambda l: l.account_id.apm_advance_account)
            if not advance_lines:
                skipped.append(_("%s: su contrapartida no está en una cuenta «Usada para Anticipos»",
                                 payment.display_name))
                continue
            account = advance_lines[0].account_id
            # No se toca el asiento publicado: solo los campos del módulo.
            payment.with_context(skip_account_move_synchronization=True).write({
                'apm_is_advance': True,
                'apm_advance_account_id': account.id,
            })
            advance_lines.filtered(lambda l: l.account_id == account).write({'apm_is_advance_line': True})
            marked |= payment
        message = _("%s pago(s) marcados como anticipo.", len(marked))
        if skipped:
            message += "\n" + _("Sin cambios:") + "\n" + "\n".join(skipped)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Marcar como anticipo"),
                'message': message,
                'type': 'success' if marked and not skipped else 'warning',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _prepare_move_counterpart_lines(self, default_values):
        vals_list = super()._prepare_move_counterpart_lines(default_values)
        if self.apm_is_advance and self.apm_advance_account_id and self.destination_account_id == self.apm_advance_account_id:
            for vals in vals_list:
                vals['apm_is_advance_line'] = True
        return vals_list

    @api.depends(
        'apm_is_advance',
        'move_id.line_ids.apm_is_advance_line',
        'move_id.line_ids.amount_residual',
        'move_id.line_ids.amount_residual_currency',
    )
    def _compute_apm_residual(self):
        for payment in self:
            if not payment.apm_is_advance:
                payment.apm_residual = 0.0
                continue
            residual = 0.0
            for line in payment.move_id.line_ids.filtered('apm_is_advance_line'):
                if line.currency_id:
                    residual += abs(line.amount_residual_currency)
                else:
                    residual += abs(line.amount_residual)
            payment.apm_residual = residual

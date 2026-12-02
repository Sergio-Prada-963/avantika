# -*- coding: utf-8 -*-
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    dynamic_line_ids = fields.One2many('account.payment.dynamic.line', 'payment_id')
    has_dynamic_lines = fields.Boolean(compute='_compute_has_dynamic_lines')

    @api.depends('dynamic_line_ids')
    def _compute_has_dynamic_lines(self):
        for payment in self:
            payment.has_dynamic_lines = bool(payment.dynamic_line_ids)

    def _prepare_move_counterpart_lines(self, default_values):
        # EXTENDS account: cuando el pago viene de un registro de pago
        # multifactura, se reparte la contrapartida en una línea por factura
        # en vez de una sola línea con el total combinado.
        self.ensure_one()
        lines = self.dynamic_line_ids.filtered(lambda l: l.kind == 'counterpart')
        if not lines:
            return super()._prepare_move_counterpart_lines(default_values)
        vals_list = [line._to_move_line_vals(default_values['name']) for line in lines]

        # Lo que no cubren las contrapartidas por factura (el cliente pagó de
        # más o de menos) va a la cuenta de ajuste elegida en el asistente. Se
        # calcula aquí, y no al crear el pago, para que siga cuadrando si el
        # pago se edita después.
        diff_currency = default_values['amount_currency'] - sum(v['amount_currency'] for v in vals_list)
        diff_balance = default_values['balance'] - sum(v['balance'] for v in vals_list)
        if self.currency_id.is_zero(diff_currency) and self.company_currency_id.is_zero(diff_balance):
            return vals_list
        writeoff = self.dynamic_line_ids.filtered(lambda l: l.kind == 'writeoff')[:1]
        if writeoff:
            vals_list.append({
                'name': writeoff.name or default_values['name'],
                'date_maturity': self.date,
                'partner_id': writeoff.partner_id.id,
                'account_id': writeoff.account_id.id,
                'currency_id': self.currency_id.id,
                'amount_currency': diff_currency,
                'balance': diff_balance,
            })
        elif self.currency_id.is_zero(diff_currency):
            # Solo redondeo de conversión de moneda: se absorbe en la última
            # contrapartida.
            vals_list[-1]['balance'] += diff_balance
        else:
            raise UserError(_(
                "El importe del pago %(payment)s no coincide con lo que suman las "
                "facturas incluidas más sus retenciones (diferencia: %(difference)s) y "
                "el pago no tiene cuenta de ajuste. Registre el pago desde la factura "
                "con 'Marcar como totalmente pagado' o ajuste el importe.",
                payment=self.display_name, difference=diff_currency,
            ))
        return vals_list

    def _prepare_move_withholding_lines(self, default_values):
        # EXTENDS account: agrega una línea de retención por cada impuesto
        # que se sumó dinámicamente desde el registro de pago multifactura
        # (sin modificar la factura original).
        self.ensure_one()
        lines = super()._prepare_move_withholding_lines(default_values)
        dynamic_lines = self.dynamic_line_ids.filtered(lambda l: l.kind == 'withholding')
        return lines + [line._to_move_line_vals(line.name) for line in dynamic_lines]

    def _synchronize_to_moves(self, changed_fields):
        # EXTENDS account: el nativo solo actualiza UNA línea de contrapartida
        # y combina la diferencia en una sola línea, así que al editar un pago
        # con contrapartidas por factura descuadraba el asiento. Para esos
        # pagos se reconstruyen todas las líneas (contrapartidas, retenciones
        # y diferencia) a partir de las líneas dinámicas.
        dynamic = self.filtered(lambda p: any(l.kind == 'counterpart' for l in p.dynamic_line_ids))
        super(AccountPayment, self - dynamic)._synchronize_to_moves(changed_fields)
        if not dynamic or not any(f in changed_fields for f in self._get_trigger_fields_to_synchronize()):
            return
        for pay in dynamic:
            if pay.move_id.state == 'posted':
                continue
            if 'amount' in changed_fields and len(pay._seek_for_lines()[0]) > 1:
                raise UserError(_("You cannot change the amount of a payment with multiple liquidity lines."))
            line_ids_commands = [Command.delete(line.id) for line in pay.move_id.line_ids]
            line_ids_commands += [Command.create(vals) for vals in pay._prepare_move_line_default_vals()]
            to_write = {
                'date': pay.date,
                'partner_id': pay.partner_id.id,
                'currency_id': pay.currency_id.id,
                'partner_bank_id': pay.partner_bank_id.id,
                'line_ids': line_ids_commands,
            }
            if 'journal_id' in changed_fields:
                to_write.update({'name': '/', 'journal_id': pay.journal_id.id})
            pay.move_id.with_context(skip_invoice_sync=True).write(to_write)

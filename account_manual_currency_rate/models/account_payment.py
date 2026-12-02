# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .res_currency import TRM_DIGITS, UNITS_HELP, rate_to_trm, trm_to_rate, trm_was_edited


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    # Tasa interna: unidades de la moneda del pago por 1 unidad de la moneda
    # de la compañía (ej. USD por 1 COP), igual que las tasas nativas de
    # Odoo. El usuario no la ve: digita la TRM (pesos por 1 USD) en
    # `currency_trm`, que la guarda invertida.
    manual_currency_rate = fields.Float(
        string="Currency Rate",
        digits=0,
        help="Tasa interna del pago (moneda del pago por 1 unidad de la moneda "
             "de la compañía). Se digita en el campo TRM.",
    )
    manual_currency_rate_is_manual = fields.Boolean(
        copy=False,
        help="La TRM la digitó el usuario: no se reemplaza al cambiar la fecha, "
             "el diario o el importe. Solo un cambio de moneda o el botón "
             "'Tomar tasa del día' la reemplazan.",
    )
    currency_trm_units = fields.Float(
        string="Unidades TRM",
        digits=TRM_DIGITS,
        default=1.0,
        help=UNITS_HELP,
    )
    currency_trm = fields.Float(
        string="TRM",
        digits=TRM_DIGITS,
        compute='_compute_currency_trm',
        inverse='_inverse_currency_trm',
        help="Pesos (moneda de la compañía) por 1 unidad de la moneda del pago, "
             "por ejemplo la TRM que liquidó el banco. Se usa en todas las "
             "líneas del asiento del pago.",
    )
    expected_currency_rate = fields.Float(
        compute='_compute_expected_currency_rate',
        digits=0,
    )
    currency_rate_warning = fields.Char(compute='_compute_currency_rate_warning')

    @api.depends('currency_id', 'company_id', 'date')
    def _compute_expected_currency_rate(self):
        for payment in self:
            if payment.currency_id and payment.company_id:
                payment.expected_currency_rate = self.env['res.currency']._get_conversion_rate(
                    from_currency=payment.company_id.currency_id,
                    to_currency=payment.currency_id,
                    company=payment.company_id,
                    date=payment.date or fields.Date.context_today(payment),
                )
            else:
                payment.expected_currency_rate = 1

    @api.depends('manual_currency_rate', 'currency_trm_units')
    def _compute_currency_trm(self):
        for payment in self:
            payment.currency_trm = rate_to_trm(payment.manual_currency_rate, payment.currency_trm_units)

    def _inverse_currency_trm(self):
        for payment in self:
            payment.manual_currency_rate = trm_to_rate(payment.currency_trm, payment.currency_trm_units)
            payment.manual_currency_rate_is_manual = True

    @api.depends('currency_id', 'company_id', 'date')
    def _compute_currency_rate_warning(self):
        for payment in self:
            payment.currency_rate_warning = payment.currency_id._get_stale_rate_warning(
                payment.company_id, payment.date or fields.Date.context_today(payment))

    @api.onchange('currency_trm')
    def _onchange_currency_trm(self):
        # Solo cuando el usuario la digita: si la TRM cambió porque se
        # recalculó la tasa interna (cascada de onchange), no es manual.
        for payment in self:
            if trm_was_edited(payment.currency_trm, payment.manual_currency_rate, payment.currency_trm_units):
                payment.manual_currency_rate = trm_to_rate(payment.currency_trm, payment.currency_trm_units)
                payment.manual_currency_rate_is_manual = True

    @api.onchange('currency_id', 'company_id')
    def _onchange_reset_manual_currency_rate(self):
        # Con otra moneda, una TRM digitada para la moneda anterior ya no
        # aplica.
        for payment in self:
            payment.manual_currency_rate = payment.expected_currency_rate
            payment.manual_currency_rate_is_manual = False

    @api.onchange('date')
    def _onchange_date_manual_currency_rate(self):
        for payment in self:
            if not payment.manual_currency_rate_is_manual:
                payment.manual_currency_rate = payment.expected_currency_rate

    def refresh_manual_currency_rate(self):
        """Botón 'Tomar tasa del día'."""
        for payment in self:
            payment.manual_currency_rate = payment.expected_currency_rate
            payment.manual_currency_rate_is_manual = False

    @api.constrains('manual_currency_rate')
    def _check_manual_currency_rate(self):
        for payment in self:
            if (
                payment.currency_id
                and payment.company_id
                and payment.currency_id != payment.company_id.currency_id
                and payment.manual_currency_rate < 0
            ):
                raise ValidationError(_("The currency rate must be strictly positive."))

    def write(self, vals):
        res = super().write(vals)
        # La TRM no está entre los campos que Odoo sincroniza con el asiento:
        # si cambia con el pago en borrador, se reconstruyen sus líneas.
        if 'manual_currency_rate' in vals:
            self.filtered(lambda p: p.move_id.state == 'draft')._synchronize_to_moves({'date'})
        return res

    def action_apply_manual_currency_rate(self):
        """Botón: reconstruye ya las líneas del asiento con la TRM."""
        for payment in self:
            if payment.state != 'draft':
                raise UserError(_(
                    "The currency rate can only be applied while the payment "
                    "is in draft (%s).", payment.display_name,
                ))
        self.filtered('move_id')._synchronize_to_moves({'date'})

    def _uses_manual_currency_rate(self):
        self.ensure_one()
        return bool(
            self.manual_currency_rate
            and self.currency_id
            and self.company_id
            and self.currency_id != self.company_id.currency_id
        )

    def _prepare_move_lines_per_type(self, write_off_line_vals=None, force_balance=None):
        # EXTENDS account: todas las líneas del pago en su moneda (banco,
        # contrapartidas, diferencia y retenciones) se convierten con la TRM
        # del pago. Odoo solo permite forzar la línea del banco
        # (force_balance) y la ignora si hay línea de diferencia; las demás
        # quedaban con la tasa del sistema y el asiento salía descuadrado.
        res = super()._prepare_move_lines_per_type(
            write_off_line_vals=write_off_line_vals, force_balance=force_balance)
        if force_balance is not None or not self._uses_manual_currency_rate():
            return res
        company_currency = self.company_id.currency_id
        rate = self.manual_currency_rate
        all_vals = [vals for vals_list in res.values() for vals in vals_list]
        for vals in all_vals:
            if vals.get('currency_id') != self.currency_id.id:
                continue
            amount_currency = vals.get('amount_currency') or 0.0
            vals['balance'] = company_currency.round(amount_currency / rate) if amount_currency else 0.0

        # Centavos de redondeo: a la contrapartida más grande.
        difference = company_currency.round(sum(vals.get('balance', 0.0) for vals in all_vals))
        if not company_currency.is_zero(difference):
            target = res.get('counterpart_lines') or res.get('liquidity_lines')
            biggest = max(target, key=lambda v: abs(v.get('balance', 0.0)))
            biggest['balance'] -= difference

        # Líneas que solo traían diferencia de tasa (sin monto en moneda).
        for key in ('write_off_lines', 'withholding_lines', 'counterpart_lines'):
            if key in res and len(res[key]) > (1 if key == 'counterpart_lines' else 0):
                res[key] = [
                    vals for vals in res[key]
                    if vals.get('amount_currency') or not company_currency.is_zero(vals.get('balance', 0.0))
                ]
        return res

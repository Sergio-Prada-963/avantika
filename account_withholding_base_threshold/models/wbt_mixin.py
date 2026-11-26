# -*- coding: utf-8 -*-
from datetime import datetime

from markupsafe import Markup

from odoo import Command, _, api, fields, models
from odoo.tools import float_compare


class WbtWithholdingMixin(models.AbstractModel):
    """A10: lógica común de retenciones para factura, cotización y orden de compra.

    Cada modelo que hereda debe tener: company_id, currency_id, partner_id,
    fiscal_position_id, y líneas con product_id, price_subtotal y tax_ids.
    Debe implementar los métodos marcados como "a implementar".

    Las retenciones de una línea se calculan una sola vez, al crearse la
    línea. Después solo se recalculan con el botón de actualizar impuestos
    del documento, para no revertir los cambios manuales del usuario.
    """
    _name = 'wbt.withholding.mixin'
    _description = 'Retenciones automáticas por base UVT (mixin)'

    # ------------------------------------------------------------------
    # A implementar en cada modelo
    # ------------------------------------------------------------------
    def _wbt_type_tax_use(self):
        raise NotImplementedError

    def _wbt_is_editable(self):
        raise NotImplementedError

    def _wbt_lines(self):
        raise NotImplementedError

    def _wbt_lines_field(self):
        raise NotImplementedError

    def _wbt_date(self):
        return fields.Date.context_today(self)

    def _wbt_line_city(self, line, kind):
        """Ciudad de la operación de la línea (para ReteICA)."""
        return self.env['res.city']

    def _wbt_line_account(self, line):
        """Cuenta contable de la línea. None = el documento no maneja cuentas
        por línea (ventas/compras) y el filtro de cuentas se ignora."""
        return None

    # ------------------------------------------------------------------
    # Comunes
    # ------------------------------------------------------------------
    def _wbt_sync_new_lines(self, lines):
        """Calcula las retenciones de líneas recién creadas fuera del
        create/write del documento (importaciones, código, edición en lista)."""
        ctx = self.env.context
        if ctx.get('wbt_skip_sync') or ctx.get('wbt_doc_op'):
            return
        for doc in self:
            doc._wbt_sync_withholding_taxes(lines=lines)

    def _wbt_write_new_lines(self, vals, write):
        """Ejecuta ``write`` y calcula las retenciones solo de las líneas que
        ese write haya creado."""
        if self.env.context.get('wbt_skip_sync') or not (set(self._wbt_lines_fields()) & set(vals)):
            return write(vals)
        before = {doc.id: set(doc._wbt_lines().ids) for doc in self}
        res = write(vals)
        for doc in self:
            new_lines = doc._wbt_lines().filtered(lambda l: l.id not in before[doc.id])
            if new_lines:
                doc._wbt_sync_withholding_taxes(lines=new_lines)
        return res

    def _wbt_lines_fields(self):
        return [self._wbt_lines_field()]

    # ------------------------------------------------------------------
    # Trazabilidad de cambios manuales de impuestos en el chatter
    # ------------------------------------------------------------------
    @api.model
    def _wbt_write_logging_taxes(self, tracked, doc_field, vals, write):
        """Ejecuta ``write`` de líneas y deja en el chatter del documento los
        impuestos agregados/quitados a mano en las líneas ``tracked``.

        No se registran los cambios del propio módulo (wbt_skip_sync) ni los
        del botón de actualizar impuestos (wbt_no_tax_log), que deja su
        propio mensaje.
        """
        ctx = self.env.context
        if 'tax_ids' not in vals or ctx.get('wbt_skip_sync') or ctx.get('wbt_no_tax_log'):
            return write(vals)
        old_taxes = {line.id: line.tax_ids for line in tracked}
        res = write(vals)
        for doc in tracked[doc_field]:
            rows = []
            for line in tracked.filtered(lambda l: l[doc_field] == doc):
                added = line.tax_ids - old_taxes[line.id]
                removed = old_taxes[line.id] - line.tax_ids
                if not added and not removed:
                    continue
                parts = []
                if added:
                    parts.append(Markup('%s <span style="color:#28a745;font-weight:bold;">%s</span>') % (
                        _("agregados:"), ', '.join(added.mapped('name'))))
                if removed:
                    parts.append(Markup('%s <span style="color:#dc3545;text-decoration:line-through;">%s</span>') % (
                        _("quitados:"), ', '.join(removed.mapped('name'))))
                label = line.product_id.display_name or line.name or _("Línea")
                rows.append(Markup('<li><b>%s</b>: %s</li>') % (label, Markup('; ').join(parts)))
            if rows:
                doc.message_post(body=Markup('%s<ul>%s</ul>') % (
                    _("Impuestos modificados manualmente:"), Markup('').join(rows)))
        return res

    def _wbt_line_kind(self, product, no_product_mode):
        if product:
            return 'service' if product.type == 'service' else 'goods'
        return no_product_mode if no_product_mode in ('goods', 'service') else False

    def _wbt_reteica_allowed(self, tax):
        """Ventas: el cliente debe tener 'Me retiene ICA'.
        Compras: la tarifa debe estar en 'Tarifas ReteICA' del proveedor."""
        partner = self.partner_id.commercial_partner_id
        if self._wbt_type_tax_use() == 'sale':
            return bool(partner.wbt_reteica_agent)
        return tax._origin in partner.wbt_reteica_tax_ids._origin

    def _wbt_to_company_currency(self, amount, date):
        """A3: la base se compara en la moneda de la compañía."""
        company = self.company_id
        currency = self.currency_id or company.currency_id
        if not currency or currency == company.currency_id:
            return amount
        if isinstance(date, datetime):
            date = date.date()
        return currency._convert(amount, company.currency_id, company, date or fields.Date.context_today(self))

    def _wbt_sync_withholding_taxes(self, lines=None):
        """Calcula las retenciones del documento.

        :param lines: si se indica, solo se modifican esas líneas (las demás
            cuentan para la base "Total" pero conservan sus impuestos).
        """
        if self.env.context.get('wbt_skip_sync'):
            return
        Tax = self.env['account.tax']
        for doc in self:
            if not doc._wbt_is_editable():  # A8 / A9
                continue
            company = doc.company_id
            uvt_value = company.uvt_value
            if uvt_value <= 0:
                # Sin Valor UVT el módulo no toca los impuestos (U9).
                continue
            doc_lines = doc._wbt_lines()  # A6: solo líneas de producto
            if not doc_lines or (lines is not None and not (doc_lines & lines)):
                continue
            managed = Tax.search(Tax._wbt_managed_domain(company, doc._wbt_type_tax_use()))
            if not managed:
                continue

            fpos = doc.fiscal_position_id
            no_product_mode = company.wbt_no_product_mode or 'exclude'
            date = doc._wbt_date()
            rounding = company.currency_id.rounding or 0.01

            info = []
            for line in doc_lines:
                current = line.tax_ids._origin
                kind = doc._wbt_line_kind(line.product_id, no_product_mode)
                info.append({
                    'line': line,
                    'current': current,
                    'base_taxes': current - managed,
                    'product': line.product_id,
                    'account': doc._wbt_line_account(line),
                    'kind': kind,
                    'city': doc._wbt_line_city(line, kind)._origin,
                    'amount': doc._wbt_to_company_currency(line.price_subtotal, date),
                    'desired': Tax,
                })

            for tax in managed:
                if not tax._wbt_applies_to_fpos(fpos):  # A1
                    continue
                if tax.is_reteica and not doc._wbt_reteica_allowed(tax):
                    continue
                eligible = [
                    li for li in info
                    if tax._wbt_line_in_scope(li['product'], li['base_taxes'], no_product_mode,
                                              li['account'])  # A2
                    and (not tax.is_reteica or (li['city'] and li['city'] == tax.city_id))  # A4
                ]
                if not eligible:
                    continue
                if tax.uvt_base and tax.uvt_quantity > 0:  # A5: 0 UVT = aplica siempre
                    minimum = tax.uvt_quantity * uvt_value
                    if tax.uvt_base_type == 'total':
                        # A3: solo las líneas a las que aplica (y mismo municipio en ReteICA)
                        base = sum(li['amount'] for li in eligible)
                        if float_compare(base, minimum, precision_rounding=rounding) < 0:
                            eligible = []
                    else:
                        eligible = [
                            li for li in eligible
                            if float_compare(li['amount'], minimum, precision_rounding=rounding) >= 0
                        ]
                for li in eligible:
                    li['desired'] |= tax

            # A10: una sola escritura con el conjunto final de impuestos
            commands = []
            for li in info:
                if lines is not None and li['line'] not in lines:
                    continue
                new_taxes = li['base_taxes'] | li['desired']
                if set(new_taxes.ids) == set(li['current'].ids):
                    continue
                line = li['line']
                if not isinstance(line.id, int):
                    line.tax_ids = new_taxes  # onchange
                else:
                    commands.append(Command.update(line.id, {'tax_ids': [Command.set(new_taxes.ids)]}))
            if commands:
                doc.with_context(wbt_skip_sync=True).write({doc._wbt_lines_field(): commands})

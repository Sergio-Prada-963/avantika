# -*- coding: utf-8 -*-
import re

from odoo import api, models

RETEIVA_PERCENT_PARAM = 'account_multi_invoice_dynamic_withholding.reteiva_vat_percent'
RETEIVA_NAME_RE = re.compile(r'r(e)?te\s*(iva|vat)', re.IGNORECASE)


class AccountTax(models.Model):
    _inherit = 'account.tax'

    @api.model
    def _get_withholding_candidate_taxes(self, company, move_type, already_applied_taxes=None):
        """Impuestos candidatos a ser aplicados como retención dinámica en el
        wizard de pago multifactura.

        Combina como UNIÓN los impuestos marcados por cualquiera de los
        mecanismos de clasificación de retención presentes en la base de
        datos (nativo Odoo, DIAN/Enterprise, taxonomía custom del cliente, o
        la convención genérica de "amount negativo"), de forma que un
        impuesto mal clasificado en una sola taxonomía igual aparezca como
        candidato.
        """
        type_tax_use = 'purchase' if move_type in ('in_invoice', 'in_refund', 'in_receipt') else 'sale'
        domain = [
            *self.env['account.tax']._check_company_domain(company),
            ('type_tax_use', '=', type_tax_use),
        ]
        base_taxes = self.search(domain)

        candidates = self.env['account.tax']
        if 'is_withholding_tax_on_payment' in base_taxes._fields:
            candidates |= base_taxes.filtered('is_withholding_tax_on_payment')
        if 'l10n_co_edi_type' in base_taxes._fields:
            candidates |= base_taxes.filtered(lambda t: t.l10n_co_edi_type.retention)
        if 'tributes' in base_taxes._fields:
            candidates |= base_taxes.filtered(lambda t: t.tributes in ('05', '06', '07'))
        candidates |= base_taxes.filtered(lambda t: t.amount_type == 'percent' and t.amount < 0)

        if already_applied_taxes:
            candidates -= already_applied_taxes
        return candidates

    @api.model
    def _get_reteiva_vat_percent(self):
        """Porcentaje del IVA que se retiene como ReteIVA (15 por defecto).
        Se puede cambiar con el parámetro del sistema
        account_multi_invoice_dynamic_withholding.reteiva_vat_percent."""
        value = self.env['ir.config_parameter'].sudo().get_param(RETEIVA_PERCENT_PARAM, '15')
        try:
            return float(value)
        except ValueError:
            return 15.0

    def _is_reteiva_tax(self):
        """ReteIVA: tipo DIAN 05 si está la localización; si no, por nombre."""
        self.ensure_one()
        if 'l10n_co_edi_type' in self._fields and self.l10n_co_edi_type:
            return self.l10n_co_edi_type.code == '05'
        return bool(RETEIVA_NAME_RE.search(self.name or ''))

    @api.model
    def _is_vat_tax(self, tax):
        """IVA: tipo DIAN 01 si está la localización; si no, cualquier
        impuesto con tarifa positiva que no sea retención."""
        if 'l10n_co_edi_type' in tax._fields and tax.l10n_co_edi_type:
            return tax.l10n_co_edi_type.code == '01'
        return tax.amount > 0 and not tax._is_reteiva_tax()

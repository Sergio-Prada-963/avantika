from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """El antiguo «Diario de Anticipos» servía para el pago y la
    legalización. Ahora se separan: si el configurado no es banco o caja
    (no sirve para registrar pagos), pasa a ser el diario de legalización y
    el diario por defecto del pago queda vacío."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    for company in env['res.company'].search([]):
        for payment_field, legalization_field in (
            ('apm_advance_journal_customer_id', 'apm_legalization_journal_customer_id'),
            ('apm_advance_journal_supplier_id', 'apm_legalization_journal_supplier_id'),
        ):
            journal = company[payment_field]
            if journal and journal.type not in ('bank', 'cash'):
                if not company[legalization_field]:
                    company[legalization_field] = journal
                company[payment_field] = False

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    apm_advance_receivable_account_id = fields.Many2one(
        'account.account',
        string="Cuenta de Anticipos de Clientes",
        help="Cuenta de pasivo por defecto para contabilizar los cobros "
             "anticipados de clientes que aún no tienen factura.",
    )
    apm_advance_payable_account_id = fields.Many2one(
        'account.account',
        string="Cuenta de Anticipos a Proveedores",
        help="Cuenta de activo por defecto para contabilizar los pagos "
             "anticipados a proveedores que aún no tienen factura.",
    )
    apm_advance_journal_customer_id = fields.Many2one(
        'account.journal',
        string="Diario por Defecto de Anticipos de Clientes",
        domain="[('type', 'in', ('bank', 'cash'))]",
        help="Banco o caja que se propone al crear un anticipo de cliente "
             "desde el menú de anticipos. El usuario puede elegir otro.",
    )
    apm_advance_journal_supplier_id = fields.Many2one(
        'account.journal',
        string="Diario por Defecto de Anticipos a Proveedores",
        domain="[('type', 'in', ('bank', 'cash'))]",
        help="Banco o caja que se propone al crear un anticipo a proveedor "
             "desde el menú de anticipos. El usuario puede elegir otro.",
    )
    apm_legalization_journal_customer_id = fields.Many2one(
        'account.journal',
        string="Diario de Legalización de Anticipos de Clientes",
        domain="[('type', '=', 'general')]",
        help="Diario donde se crean los asientos que aplican un anticipo de "
             "cliente contra una factura. Si se deja vacío se usa el primer "
             "diario de operaciones varias de la compañía.",
    )
    apm_legalization_journal_supplier_id = fields.Many2one(
        'account.journal',
        string="Diario de Legalización de Anticipos a Proveedores",
        domain="[('type', '=', 'general')]",
        help="Diario donde se crean los asientos que aplican un anticipo a "
             "proveedor contra una factura. Si se deja vacío se usa el primer "
             "diario de operaciones varias de la compañía.",
    )

    @api.constrains('apm_advance_journal_customer_id', 'apm_advance_journal_supplier_id')
    def _check_apm_advance_journals(self):
        for company in self:
            for journal, direction, label in (
                (company.apm_advance_journal_customer_id, 'inbound', _("clientes")),
                (company.apm_advance_journal_supplier_id, 'outbound', _("proveedores")),
            ):
                if not journal:
                    continue
                if journal.type not in ('bank', 'cash'):
                    raise ValidationError(_(
                        "El diario por defecto de anticipos de %(label)s debe ser un "
                        "banco o una caja, y «%(journal)s» no lo es. Para que los "
                        "asientos de legalización vayan a ese diario, configúrelo en "
                        "«Diario de Legalización de Anticipos de %(label)s».",
                        label=label, journal=journal.display_name,
                    ))
                methods = (journal.inbound_payment_method_line_ids if direction == 'inbound'
                           else journal.outbound_payment_method_line_ids)
                if not methods:
                    raise ValidationError(_(
                        "El diario «%(journal)s» no tiene métodos de pago %(kind)s. "
                        "Agréguelos en Contabilidad > Configuración > Diarios > "
                        "%(journal)s, pestaña «%(tab)s».",
                        journal=journal.display_name,
                        kind=_("entrantes") if direction == 'inbound' else _("salientes"),
                        tab=_("Pagos entrantes") if direction == 'inbound' else _("Pagos salientes"),
                    ))

    def _apm_get_default_payment_journal(self, payment_type):
        self.ensure_one()
        return (self.apm_advance_journal_customer_id if payment_type == 'inbound'
                else self.apm_advance_journal_supplier_id)

    def _apm_get_legalization_journal(self, is_customer_side):
        self.ensure_one()
        journal = (self.apm_legalization_journal_customer_id if is_customer_side
                   else self.apm_legalization_journal_supplier_id)
        if not journal:
            journal = self.env['account.journal'].search([
                *self.env['account.journal']._check_company_domain(self),
                ('type', '=', 'general'),
            ], limit=1)
        if not journal:
            raise UserError(_(
                "No hay un diario de operaciones varias para registrar la "
                "legalización del anticipo. Configure el «Diario de Legalización "
                "de Anticipos» en Contabilidad > Configuración > Ajustes."
            ))
        return journal

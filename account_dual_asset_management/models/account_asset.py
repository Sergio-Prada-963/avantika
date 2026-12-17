# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import UserError

ACCOUNT_DOMAIN_EXCLUDE_TYPES = (
    'asset_receivable', 'liability_payable', 'asset_cash', 'liability_credit_card', 'off_balance',
)


class AccountAsset(models.Model):
    _inherit = 'account.asset'

    alterno_method = fields.Selection([
        ('linear', 'Línea Recta'),
        ('degressive', 'Decreciente'),
        ('degressive_then_linear', 'Decreciente y luego Línea Recta'),
    ], string='Método', default='linear')
    alterno_method_number = fields.Integer(string='Duración', default=5)
    alterno_method_period = fields.Selection(
        [('1', 'Meses'), ('12', 'Años')],
        string='Número de Meses en un Periodo', default='12')
    alterno_prorata_computation_type = fields.Selection([
        ('none', 'Sin Prorrateo'),
        ('constant_periods', 'Periodos Constantes'),
        ('daily_computation', 'Basado en días por periodo'),
    ], string='Cálculo', default='constant_periods')

    alterno_account_asset_id = fields.Many2one(
        'account.account', string='Cuenta de Activo Fijo',
        check_company=True,
        domain="[('account_type', '!=', 'off_balance')]")
    alterno_account_depreciation_id = fields.Many2one(
        'account.account', string='Cuenta de Depreciación',
        check_company=True,
        domain=[('account_type', 'not in', ACCOUNT_DOMAIN_EXCLUDE_TYPES)])
    alterno_account_depreciation_expense_id = fields.Many2one(
        'account.account', string='Cuenta de Gastos',
        check_company=True,
        domain=[('account_type', 'not in', ACCOUNT_DOMAIN_EXCLUDE_TYPES)])
    alterno_journal_id = fields.Many2one(
        'account.journal', string='Diario',
        check_company=True,
        domain="[('type', '=', 'general')]")

    # Campos propios para las pestañas de depreciación: un "domain" puesto
    # solo en la vista NO filtra qué registros ya vinculados se muestran en
    # un campo One2many (el widget de lista siempre pinta todos los ids ya
    # cargados; ese domain de vista solo restringe la búsqueda al agregar).
    # Para que cada pestaña muestre únicamente lo suyo, el domain debe ir en
    # la definición Python del campo, que sí se aplica al calcular su valor.
    native_depreciation_move_ids = fields.One2many(
        'account.move', 'asset_id', string='Líneas de Depreciación Nativa',
        domain=[('is_alternate_depreciation', '=', False)])
    alterno_depreciation_move_ids = fields.One2many(
        'account.move', 'asset_id', string='Líneas de Depreciación Alterna',
        domain=[('is_alternate_depreciation', '=', True)])

    def validate(self):
        res = super().validate()
        for asset in self:
            asset._generate_alternate_depreciation_moves()
        return res

    def compute_depreciation_board(self, date=False):
        """El botón "Calcular Depreciación" (visible en borrador, antes de
        confirmar) solo recalculaba la tabla nativa. Lo extendemos para que
        también (re)genere la vista previa de la tabla alterna, igual que ya
        ocurre al confirmar el activo."""
        res = super().compute_depreciation_board(date=date)
        for asset in self:
            asset._generate_alternate_depreciation_moves(date=date)
        return res

    def _generate_alternate_depreciation_moves(self, date=False):
        """Genera, sobre este mismo activo, una segunda tabla de
        depreciación calculada con los parámetros "alterno_*", reutilizando
        el motor nativo de cálculo (_recompute_board) tal cual, sin
        reimplementarlo. Los asientos resultantes se marcan con
        is_alternate_depreciation=True para distinguirlos de los nativos.

        Se puede invocar más de una vez sobre el mismo activo (p.ej. al
        pulsar "Calcular Depreciación" repetidamente en borrador, o luego de
        nuevo al confirmarlo): antes de recalcular se eliminan los asientos
        alternos en borrador previos, igual que hace Odoo con los nativos."""
        self.ensure_one()
        alterno_fields = (
            self.alterno_journal_id, self.alterno_account_depreciation_id,
            self.alterno_account_depreciation_expense_id,
        )
        if not any(alterno_fields):
            return
        if not all(alterno_fields):
            raise UserError(_(
                'La "Contabilidad Alterna" del activo "%(asset)s" está incompleta: se '
                'necesitan el Diario, la Cuenta de Depreciación y la Cuenta de Gastos '
                "(la Cuenta de Activo Fijo es opcional) para generar la depreciación alterna.",
                asset=self.name,
            ))

        self.alterno_depreciation_move_ids.filtered(
            lambda mv: mv.state == 'draft' and (mv.date >= date if date else True)
        ).unlink()

        virtual_asset = self.new(origin=self)
        virtual_asset.update({
            'method': self.alterno_method,
            'method_number': self.alterno_method_number,
            'method_period': self.alterno_method_period,
            'method_progress_factor': self.method_progress_factor,
            'prorata_computation_type': self.alterno_prorata_computation_type,
            'account_asset_id': self.alterno_account_asset_id.id,
            'account_depreciation_id': self.alterno_account_depreciation_id.id,
            'account_depreciation_expense_id': self.alterno_account_depreciation_expense_id.id,
            'journal_id': self.alterno_journal_id.id,
            # The native engine reads depreciation_move_ids as the "already
            # posted" baseline: it must only see previously generated
            # ALTERNATE moves, never the native ones on the real record.
            'depreciation_move_ids': [(6, 0, self.alterno_depreciation_move_ids.ids)],
        })
        depreciation_move_values = virtual_asset._recompute_board(date)
        for move_vals in depreciation_move_values:
            # _prepare_move_for_asset_depreciation() stamped the virtual
            # (fake) id here; point it back to the real, persisted asset.
            move_vals['asset_id'] = self.id
            move_vals['is_alternate_depreciation'] = True

        moves = self.env['account.move'].create(depreciation_move_values)
        moves_to_post = moves.filtered(lambda move: move.asset_id.state == 'open')
        moves_to_post._post()


class AccountMove(models.Model):
    _inherit = 'account.move'

    is_alternate_depreciation = fields.Boolean(
        string='Es Depreciación Alterna', copy=False,
        help=_("Marca técnica: identifica los asientos generados por el "
               "Método de Depreciación Alterno de un activo, separándolos "
               "de los asientos de depreciación nativos del mismo activo."),
    )

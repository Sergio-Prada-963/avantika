# -*- coding: utf-8 -*-
from odoo import _, models

# La TRM se digita en pesos por 1 unidad de la moneda extranjera; 4
# decimales cubren la TRM oficial (2) y la de los bancos.
TRM_DIGITS = (16, 4)
UNITS_HELP = (
    "Cantidad de la moneda del documento a la que equivale la TRM (por defecto 1). "
    "Permite escribirla en la dirección más cómoda: por ejemplo, en una compañía en "
    "dólares, '1 USD por 3.123 COP' en vez de '0,0003 USD por 1 COP'."
)
# Días sin tasa nueva en el sistema a partir de los cuales se avisa.
STALE_RATE_DAYS = 3


def _units(units):
    return units if units and units > 0 else 1.0


def rate_to_trm(rate, units=1.0):
    """Tasa interna de Odoo (moneda del documento por 1 unidad de la moneda de
    la compañía) -> TRM: unidades de la moneda de la compañía por `units`
    unidades de la moneda del documento (ej. 3.123 COP por 1 USD, o 1 USD
    por 3.123 COP)."""
    return _units(units) / rate if rate else 0.0


def trm_to_rate(trm, units=1.0):
    return _units(units) / trm if trm else 0.0


def trm_was_edited(trm, rate, units=1.0):
    """True si la TRM mostrada no corresponde a la tasa interna, es decir, el
    usuario la acaba de digitar (y no viene de recalcular la tasa o de cambiar
    las unidades)."""
    return bool(trm) and round(trm, TRM_DIGITS[1]) != round(rate_to_trm(rate, units), TRM_DIGITS[1])


class ResCurrency(models.Model):
    _inherit = 'res.currency'

    def _get_stale_rate_warning(self, company, date):
        """Aviso si la última tasa de esta moneda en el sistema tiene más de
        STALE_RATE_DAYS días respecto a `date` (por ejemplo, el EUR, que el
        proveedor automático no actualiza)."""
        if not self or not company or not date or self == company.currency_id:
            return False
        self.ensure_one()
        last_rate = self.env['res.currency.rate'].search([
            ('currency_id', '=', self.id),
            ('company_id', 'in', [False] + company.parent_ids.ids),
            ('name', '<=', date),
        ], order='name desc', limit=1)
        if not last_rate:
            return _("No hay tasa de %(currency)s en el sistema para esta fecha: digite la TRM.",
                     currency=self.name)
        days = (date - last_rate.name).days
        if days <= STALE_RATE_DAYS:
            return False
        return _(
            "La última tasa de %(currency)s en el sistema es del %(date)s (%(days)s días "
            "antes de la fecha del documento): verifique la TRM.",
            currency=self.name, date=last_rate.name.strftime('%d/%m/%Y'), days=days,
        )

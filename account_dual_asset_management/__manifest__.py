# -*- coding: utf-8 -*-
{
    'name': 'Depreciación Alterna de Activos Fijos',
    'version': '19.0.2.0.0',
    'category': 'Accounting/Accounting',
    'summary': 'Genera una segunda tabla de depreciación en paralelo (método, duración y cuentas '
               'propios) sobre el mismo activo fijo, reutilizando el motor nativo de Odoo.',
    'description': """
Depreciación Alterna de Activos Fijos
=======================================
Extiende el módulo de Activos Fijos de Odoo Enterprise (account_asset) para
depreciar el mismo activo con dos métodos en paralelo, sin crear un segundo
registro de activo: reutiliza el motor NATIVO de cálculo de tablas de
amortización de Odoo (prorrateo, años fiscales, método decreciente, etc.)
sobre el mismo `account.asset`.

- En la pestaña "Asset" del activo se agregan dos secciones nuevas:
  "Método de Depreciación Alterno" (a la derecha de "Depreciation Method") y
  "Contabilidad Alterna" (a la derecha de "Accounting", que se reubica debajo
  del método de depreciación).
- Al confirmar el activo (botón "Confirm"), además de la tabla nativa se
  genera una segunda tabla de depreciación con los parámetros alternos,
  contabilizada con sus propias cuentas y diario.
- Ambas tablas usan el mismo modelo `account.move`; se distinguen con el
  campo técnico `is_alternate_depreciation`. La pestaña nativa "Depreciation
  Board" solo muestra los asientos nativos; una nueva pestaña "Depreciación
  Alterna" muestra únicamente los generados por el programa alterno.

Requiere el módulo `account_asset` (Enterprise).
""",
    'author': 'Sergio Rodriguez',
    'license': 'LGPL-3',
    'depends': [
        'account_asset',
    ],
    'data': [
        'views/account_asset_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}

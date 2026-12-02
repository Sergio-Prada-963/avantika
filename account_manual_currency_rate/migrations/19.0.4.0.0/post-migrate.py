# -*- coding: utf-8 -*-
"""Marca como manual la TRM que ya tienen los pagos y órdenes en moneda
extranjera (incluida la que escribía la automatización de Studio desde
x_studio_trm), para que un cambio de fecha posterior no la reemplace."""


def migrate(cr, version):
    cr.execute("""
        UPDATE account_payment p
           SET manual_currency_rate_is_manual = TRUE
          FROM res_company c
         WHERE c.id = p.company_id
           AND p.currency_id != c.currency_id
           AND COALESCE(p.manual_currency_rate, 0) > 0
    """)
    cr.execute("""
        UPDATE purchase_order o
           SET currency_rate_is_manual = TRUE
          FROM res_company c
         WHERE c.id = o.company_id
           AND o.currency_id != c.currency_id
           AND COALESCE(o.currency_rate, 0) > 0
    """)

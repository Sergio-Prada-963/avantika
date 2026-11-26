/** @odoo-module **/
import { registry } from "@web/core/registry";
import { BadgeField, badgeField } from "@web/views/fields/badge/badge_field";

// El BadgeField nativo no muestra el valor 0 (usa una comprobación de verdad),
// y 0 días = entregado hoy es un valor válido.
export class InvoicePendingDaysBadgeField extends BadgeField {
    static template = "sale_order_custom.InvoicePendingDaysBadgeField";
}

registry.category("fields").add("invoice_pending_days_badge", {
    ...badgeField,
    component: InvoicePendingDaysBadgeField,
});

/** @odoo-module **/
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListRenderer } from "@web/views/list/list_renderer";
import { InvoicePendingDashboard } from "@sale_order_custom/views/invoice_pending_dashboard";

export class InvoicePendingDashboardRenderer extends ListRenderer {
    static template = "sale_order_custom.InvoicePendingListRenderer";
    static components = { ...ListRenderer.components, InvoicePendingDashboard };
}

export const InvoicePendingDashboardListView = {
    ...listView,
    Renderer: InvoicePendingDashboardRenderer,
};

registry.category("views").add("invoice_pending_dashboard_list", InvoicePendingDashboardListView);

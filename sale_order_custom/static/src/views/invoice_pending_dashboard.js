/** @odoo-module **/
import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, onWillUpdateProps } from "@odoo/owl";

const INDICATORS = [
    { key: "verde", label: "Verde", colorClass: "bg-success-subtle text-success-emphasis", filterName: "invoice_pending_verde" },
    { key: "amarillo", label: "Amarillo", colorClass: "bg-warning-subtle text-warning-emphasis", filterName: "invoice_pending_amarillo" },
    { key: "rojo", label: "Rojo", colorClass: "bg-danger-subtle text-danger-emphasis", filterName: "invoice_pending_rojo" },
    { key: "negro", label: "Negro", colorClass: "bg-dark-subtle text-dark-emphasis", filterName: "invoice_pending_negro" },
];

export class InvoicePendingDashboard extends Component {
    static template = "sale_order_custom.InvoicePendingDashboard";
    static props = { list: { type: Object, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.indicators = INDICATORS;
        onWillStart(async () => {
            await this.updateDashboardState(this.props);
        });
        // En onWillUpdateProps `this.props` aún son los props viejos.
        onWillUpdateProps(async (nextProps) => {
            await this.updateDashboardState(nextProps);
        });
    }

    async updateDashboardState(props) {
        const domain = props.list?.domain || [];
        this.counts = await this.orm.call("sale.order", "retrieve_invoice_pending_dashboard", [domain]);
    }

    getCount(key) {
        return (this.counts && this.counts[key]) || 0;
    }

    setSearchContext(ev) {
        const filterName = ev.currentTarget.getAttribute("filter_name");
        const searchItems = this.env.searchModel.getSearchItems((item) => item.name === filterName);
        this.env.searchModel.query = [];
        for (const item of searchItems) {
            this.env.searchModel.toggleSearchItem(item.id);
        }
    }
}

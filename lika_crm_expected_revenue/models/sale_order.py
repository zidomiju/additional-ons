from odoo import api, models

# sale.order fields that can change the expected revenue of a linked
# opportunity. Order line edits are handled by sale.order.line because they do
# not reliably call sale.order.write().
REVENUE_TRIGGER_FIELDS = {
    'state',
    'amount_total',
    'currency_id',
    'date_order',
    'opportunity_id',
    'company_id',
}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _recompute_expected_revenue_from_orders(self, trigger='quotation'):
        leads = self.opportunity_id
        if leads:
            leads.sudo()._recompute_expected_revenue(trigger=trigger)

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        orders._recompute_expected_revenue_from_orders()
        return orders

    def write(self, vals):
        previous_leads = self.opportunity_id
        res = super().write(vals)
        if REVENUE_TRIGGER_FIELDS.intersection(vals):
            # When opportunity_id changes, both the old and the new
            # opportunity must be recomputed.
            leads = previous_leads | self.opportunity_id
            leads.sudo()._recompute_expected_revenue()
        return res

    def unlink(self):
        leads = self.opportunity_id
        res = super().unlink()
        leads.sudo()._recompute_expected_revenue()
        return res

    def action_confirm(self):
        # Core sale_crm updates expected_revenue to amount_untaxed of confirmed
        # orders. Recomputing after super() keeps amount_total authoritative.
        res = super().action_confirm()
        self._recompute_expected_revenue_from_orders()
        return res

from odoo import api, models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.order_id._recompute_expected_revenue_from_orders()
        return lines

    def write(self, vals):
        previous_orders = self.order_id
        res = super().write(vals)
        # A line move must refresh both the old and the new order.
        orders = previous_orders | self.order_id
        orders._recompute_expected_revenue_from_orders()
        return res

    def unlink(self):
        orders = self.order_id
        res = super().unlink()
        orders._recompute_expected_revenue_from_orders()
        return res

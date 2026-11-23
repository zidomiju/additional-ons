from odoo import api, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        leads = orders.opportunity_id
        if leads:
            leads._apply_quotation_stage()
        return orders

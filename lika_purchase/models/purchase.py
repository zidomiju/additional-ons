from odoo import models, fields, api


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    delivery_address = fields.Char(
        string="Delivery Address"
    )

    project_number = fields.Many2one(
        'sale.order',
        string="Internal Ref",
        help="This field is used to link the Sales Order",
    )

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)

        sale_order_id = self.env.context.get(
            'default_project_number'
        )

        if not sale_order_id:
            if (
                self.env.context.get('active_model') == 'sale.order'
                and self.env.context.get('active_id')
            ):
                sale_order_id = self.env.context.get('active_id')

        if sale_order_id:
            sale_order = self.env['sale.order'].browse(
                sale_order_id
            ).exists()

            if sale_order:
                vals['project_number'] = sale_order.id

        return vals
        

    def action_print_custom_purchase_order(self):
        self.ensure_one()

        report = self.env.ref(
            'lika_purchase.action_purchase_order_report'
        )

        return report.report_action(self)
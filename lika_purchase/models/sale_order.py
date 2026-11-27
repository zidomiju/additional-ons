from odoo import models, fields, api


class SaleOrder(models.Model):
    _inherit = "sale.order"

    lika_purchase_ids = fields.One2many(
        'purchase.order', 'project_number', string='Purchase Orders'
    )
    lika_purchase_count = fields.Integer(
        string="PO Count",
        compute="_compute_lika_purchase_count",
    )

    @api.depends('lika_purchase_ids')
    def _compute_lika_purchase_count(self):
        PO = self.env['purchase.order'].sudo()
        for record in self:
            so_id = record._origin.id 
            record.lika_purchase_count = (
                PO.search_count([('project_number', '=', so_id)]) if so_id else 0
            )

    def action_view_lika_purchase_order(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Purchase Order',
            'res_model': 'purchase.order',
            'view_mode': 'list,form',
            'views': [
                (self.env.ref('lika_purchase.view_purchase_order_list_custom').id, 'list'),
                (False, 'form'),
            ],
            'domain': [('project_number', '=', self.id)],
            'context': {
                'default_project_number': self.id,
                'default_origin': self.name,
            },
        }
    def action_view_purchase_order(self):

        self.ensure_one()

        return{
            'type':'ir.actions.act_window',
            'name':'Purchase Order',
            'res_model':'purchase.order',
            'view_mode':'list,form',

            'views':[
                (
                    self.env.ref(
                        'lika_purchase.view_purchase_order_list_custom'
                    ).id,
                    'list'
                ),
                (False, 'form')
            ],
            'domain':[
                ('project_number','=',self.id)
            ],
            'context':{
                'default_project_number':self.id,
                'default_origin':self.name
            },
        }
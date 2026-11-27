from odoo import fields, models


class CustomApprovalDocument(models.Model):
    _name = 'custom.approval.document'
    _description = 'Custom Approval Document'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'custom.approval.mixin']
    _order = 'id desc'

    name = fields.Char(string='Subject', required=True)
    description = fields.Text(string='Description')
    amount_total = fields.Monetary(
        string='Amount',
        currency_field='currency_id',
    )
    currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Currency',
        required=True,
        default=lambda self: self.env.company.currency_id,
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
    )

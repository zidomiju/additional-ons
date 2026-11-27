from odoo import fields, models


class CustomApprovalUserException(models.Model):
    _name = 'custom.approval.user.exception'
    _description = 'Custom Approval User Exception'
    _order = 'user_id, model_name, min_amount, id'

    user_id = fields.Many2one(
        comodel_name='res.users',
        string='User',
        required=True,
        ondelete='cascade',
        index=True,
    )
    model_name = fields.Char(
        string='Applies To Model',
        required=True,
        help="Technical model name the exception applies to.",
    )
    can_review = fields.Boolean(
        string='Can Review',
        default=False,
    )
    can_approve = fields.Boolean(
        string='Can Approve',
        default=False,
    )
    min_amount = fields.Monetary(
        string='Minimum Amount',
        currency_field='currency_id',
    )
    max_amount = fields.Monetary(
        string='Maximum Amount',
        currency_field='currency_id',
        help="Leave at 0 for no upper bound.",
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
        default=lambda self: self.env.company,
    )

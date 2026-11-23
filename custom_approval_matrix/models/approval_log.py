from odoo import fields, models


class CustomApprovalLog(models.Model):
    _name = 'custom.approval.log'
    _description = 'Custom Approval Log'
    _order = 'timestamp desc, id desc'

    request_id = fields.Many2one(
        comodel_name='custom.approval.request',
        string='Approval Request',
        required=True,
        ondelete='cascade',
        index=True,
    )
    user_id = fields.Many2one(
        comodel_name='res.users',
        string='User',
        required=True,
        default=lambda self: self.env.user,
    )
    action = fields.Selection(
        selection=[
            ('submitted', 'Submitted'),
            ('reviewed', 'Reviewed'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        string='Action',
        required=True,
    )
    timestamp = fields.Datetime(
        string='Timestamp',
        required=True,
        default=fields.Datetime.now,
    )
    notes = fields.Text(string='Notes')

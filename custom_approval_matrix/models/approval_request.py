from odoo import fields, models


class CustomApprovalRequest(models.Model):
    _name = 'custom.approval.request'
    _description = 'Custom Approval Request'
    _inherit = ['mail.thread']
    _order = 'create_date desc, id desc'

    name = fields.Char(
        string='Subject',
        default='/',
        copy=False,
    )
    res_model = fields.Char(
        string='Source Model',
        required=True,
        index=True,
        help="Technical model name of the record being approved.",
    )
    res_id = fields.Integer(
        string='Source Record',
        required=True,
        index=True,
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('pending_review', 'Pending Review'),
            ('pending_approval', 'Pending Approval'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
        copy=False,
    )
    current_approver_group_id = fields.Many2one(
        comodel_name='res.groups',
        string='Current Approver Group',
        ondelete='restrict',
        help="Legacy single-step pointer. Empty on any-one requests, which "
             "use the eligible approver groups instead.",
    )
    eligible_group_ids = fields.Many2many(
        comodel_name='res.groups',
        relation='custom_approval_request_eligible_group_rel',
        column1='request_id',
        column2='group_id',
        string='Eligible Approver Groups',
        help="Any-one requests only: one approval from any of these groups "
             "closes the document. Empty on legacy sequential requests.",
    )
    approved_by_group_id = fields.Many2one(
        comodel_name='res.groups',
        string='Approved By Group',
        readonly=True,
        ondelete='restrict',
        help="Category that actually closed the document, kept for audit.",
    )
    document_amount = fields.Monetary(
        string='Document Amount',
        currency_field='document_currency_id',
        readonly=True,
        help="Original amount in the document's own currency, before "
             "conversion to the company currency for the matrix comparison.",
    )
    document_currency_id = fields.Many2one(
        comodel_name='res.currency',
        string='Document Currency',
        readonly=True,
        help="Currency of the original document amount.",
    )
    document_class = fields.Char(
        string='Document Class',
        readonly=True,
        help="Document class resolved from the document at submit time, kept "
             "so the routing decision stays reproducible.",
    )
    creator_category = fields.Selection(
        selection=[
            ('any', 'Any Creator'),
            ('a', 'A - BOD'),
            ('b', 'B - Supervisor/Manager/Lead'),
            ('c', 'C - Admin'),
            ('d', 'D - Engineer'),
        ],
        string='Creator Category',
        readonly=True,
        help="Category of the user who created the document, snapshotted at "
             "submit time so the routing decision stays reproducible.",
    )
    amount = fields.Monetary(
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
    requested_by_id = fields.Many2one(
        comodel_name='res.users',
        string='Requested By',
        default=lambda self: self.env.user,
    )
    log_ids = fields.One2many(
        comodel_name='custom.approval.log',
        inverse_name='request_id',
        string='Approval Logs',
    )

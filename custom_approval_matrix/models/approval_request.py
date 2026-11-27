from odoo import _, api, fields, models

# Models that can own an approval request. The list is only used to build the
# ``document_ref`` selection; every entry is filtered against the registry at
# call time, because sale, purchase, stock and accounting are not all installed
# in every database.
_APPROVAL_DOCUMENT_REF_MODELS = (
    'sale.order',
    'purchase.order',
    'account.move',
    'stock.picking',
    'account.payment',
)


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
    document_ref = fields.Reference(
        string='Document',
        selection='_selection_document_ref',
        compute='_compute_document_ref',
        readonly=True,
        help="Read-only link to the document this request approved, resolved "
             "from the source model and record. Empty when the model is not "
             "installed or the source record no longer exists.",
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
            ('cancelled', 'Cancelled'),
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

    @api.model
    def _selection_document_ref(self):
        """Return the installed document models usable by ``document_ref``.

        A database may not install sale, purchase, stock or accounting, so the
        static candidate list is filtered through the registry. This keeps the
        computed reference valid and never raises when a model is missing.
        """
        labels = {
            'sale.order': _('Sale Order'),
            'purchase.order': _('Purchase Order'),
            'account.move': _('Journal Entry'),
            'stock.picking': _('Transfer'),
            'account.payment': _('Payment'),
        }
        return [
            (model_name, labels[model_name])
            for model_name in _APPROVAL_DOCUMENT_REF_MODELS
            if model_name in self.env
        ]

    @api.depends('res_model', 'res_id')
    def _compute_document_ref(self):
        """Resolve the source document without ever raising on a bad row.

        The value is empty when the model is not installed, is not one of the
        audited document models, or when the referenced record was deleted.
        ``Reference.convert_to_cache`` already turns a missing record into
        ``None``; the explicit ``exists()`` keeps the intent readable and
        avoids a value that looks resolved.
        """
        allowed = {model_name for model_name, _label in
                   self._selection_document_ref()}
        for request in self:
            if (not request.res_model
                    or request.res_model not in allowed
                    or not request.res_id):
                request.document_ref = False
                continue
            document = self.env[request.res_model].browse(
                request.res_id).exists()
            request.document_ref = document or False

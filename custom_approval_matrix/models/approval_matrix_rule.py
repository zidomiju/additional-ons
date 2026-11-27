from odoo import fields, models

# The document-class vocabulary. It is deliberately a Char rather than a
# Selection: the valid values depend on the model, and AM-3 adds one set per
# model family (lead, partner, vendor, product, delivery, payment, account,
# journal).
APPROVAL_DOCUMENT_CLASSES = (
    ('any', 'Any Document'),
    ('quotation', 'Quotation'),
    ('purchase_overhead', 'Purchase Order - Overhead'),
    ('purchase_project', 'Purchase Order - Project'),
    ('invoice', 'Customer Invoice'),
    ('vendor_bill', 'Vendor Bill'),
    ('journal_entry', 'Journal Entry'),
    ('delivery', 'Delivery Order'),
    ('payment', 'Customer Payment'),
    ('account', 'Account'),
    ('journal', 'Journal'),
)

APPROVAL_CREATOR_CATEGORIES = (
    ('any', 'Any Creator'),
    ('a', 'A - BOD'),
    ('b', 'B - Supervisor/Manager/Lead'),
    ('c', 'C - Admin'),
    ('d', 'D - Engineer'),
)


class CustomApprovalMatrixRule(models.Model):
    _name = 'custom.approval.matrix.rule'
    _description = 'Custom Approval Matrix Rule'
    _order = 'min_amount, id'

    name = fields.Char(string='Rule Name', required=True)
    model_name = fields.Char(
        string='Applies To Model',
        required=True,
        help="Technical model name the rule applies to, e.g. 'purchase.order'.",
    )
    approval_mode = fields.Selection(
        selection=[
            ('any_one', 'Any One Approver'),
            ('sequential', 'Sequential (legacy)'),
        ],
        string='Approval Mode',
        default='any_one',
        required=True,
        help="Any One Approver: a single approval from any eligible category "
             "closes the document. Sequential keeps the legacy C then B then A "
             "step chain.",
    )
    document_class = fields.Char(
        string='Document Class',
        required=True,
        default='any',
        help="Which documents of this model the rule applies to. Use 'any' to "
             "match every class. Current vocabulary: any, quotation, "
             "purchase_overhead, purchase_project, invoice, vendor_bill, "
             "journal_entry, delivery, payment, account, journal.",
    )
    creator_category = fields.Selection(
        selection=list(APPROVAL_CREATOR_CATEGORIES),
        string='Creator Category',
        required=True,
        default='any',
        help="Route on who created the document: 'any' matches every creator. "
             "The creator's own category is always removed from the required "
             "and escalation sets, so nobody approves their own document.",
    )
    min_amount = fields.Monetary(
        string='Minimum Amount',
        currency_field='currency_id',
    )
    max_amount = fields.Monetary(
        string='Maximum Amount',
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
        default=lambda self: self.env.company,
    )
    category_a_action = fields.Selection(
        selection=[
            ('none', 'None'),
            ('review', 'Review'),
            ('approve', 'Approve'),
            ('escalation', 'Escalation'),
            ('both', 'Review & Approve'),
        ],
        string='Category A Action',
        default='none',
        required=True,
    )
    category_b_action = fields.Selection(
        selection=[
            ('none', 'None'),
            ('review', 'Review'),
            ('approve', 'Approve'),
            ('escalation', 'Escalation'),
            ('both', 'Review & Approve'),
        ],
        string='Category B Action',
        default='none',
        required=True,
    )
    category_c_action = fields.Selection(
        selection=[
            ('none', 'None'),
            ('review', 'Review'),
            ('approve', 'Approve'),
            ('escalation', 'Escalation'),
            ('both', 'Review & Approve'),
        ],
        string='Category C Action',
        default='none',
        required=True,
    )
    category_a_can_create = fields.Boolean(
        string='Category A Can Create',
        default=False,
    )
    category_b_can_create = fields.Boolean(
        string='Category B Can Create',
        default=False,
    )
    category_c_can_create = fields.Boolean(
        string='Category C Can Create',
        default=False,
    )
    category_d_can_create = fields.Boolean(
        string='Category D Can Create',
        default=False,
        help="Engineers create documents but never approve them.",
    )

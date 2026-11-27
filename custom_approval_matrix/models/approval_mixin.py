from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


def _approval_requires_approver_depends(model):
    """Return the routing inputs that exist on ``model``.

    The mixin is shared by documents with different amount, currency, date and
    project fields. A callable ``@api.depends`` lets every inheriting model
    depend only on the fields it actually has, so the form recomputes after a
    line, amount, currency, date or project change before a reload.
    """
    candidates = (
        'approval_state',
        'company_id',
        'currency_id',
        'amount_total',
        'amount_untaxed',
        'amount_tax',
        'amount',
        'date_order',
        'invoice_date',
        'date',
        'pricelist_id',
        'move_type',
        'project_id',
        'project_number',
        'picking_type_id',
    )
    return tuple(name for name in candidates if name in model._fields)


class CustomApprovalMixin(models.AbstractModel):
    _name = 'custom.approval.mixin'
    _description = 'Custom Approval Mixin'
    # Pure mixin: inheriting models must provide mail.thread /
    # mail.activity.mixin themselves. Declaring them here breaks the MRO of
    # models such as account.move that already inherit mail.thread.

    _APPROVAL_CATEGORY_GROUPS = (
        ('a', 'custom_approval_matrix.group_approval_category_a'),
        ('b', 'custom_approval_matrix.group_approval_category_b'),
        ('c', 'custom_approval_matrix.group_approval_category_c'),
        ('d', 'custom_approval_matrix.group_approval_category_d'),
    )
    # Category D (Engineer) may create and view but never approves, so it has
    # no action field. Only the categories listed here can be eligible
    # approvers in any-one mode.
    _CATEGORY_ACTION_FIELDS = {
        'a': 'category_a_action',
        'b': 'category_b_action',
        'c': 'category_c_action',
    }
    _CATEGORY_CREATE_FIELDS = {
        'a': 'category_a_can_create',
        'b': 'category_b_can_create',
        'c': 'category_c_can_create',
        'd': 'category_d_can_create',
    }
    _ACTIVITY_TYPE_XMLID = 'custom_approval_matrix.mail_act_approval'

    approval_state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('pending_review', 'Pending Review'),
            ('pending_approval', 'Pending Approval'),
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
        ],
        string='Approval State',
        default='draft',
        required=True,
        tracking=True,
        copy=False,
    )
    rejection_reason = fields.Text(
        string='Rejection Reason',
        copy=False,
    )
    approval_request_ids = fields.One2many(
        comodel_name='custom.approval.request',
        compute='_compute_approval_request_ids',
        string='Approval Requests',
    )
    approval_can_review = fields.Boolean(
        string='Can Review',
        compute='_compute_approval_rights',
    )
    approval_can_approve = fields.Boolean(
        string='Can Approve',
        compute='_compute_approval_rights',
    )
    approval_can_reject = fields.Boolean(
        string='Can Reject',
        compute='_compute_approval_rights',
    )
    approval_requires_approver = fields.Boolean(
        string='Requires Approver',
        compute='_compute_approval_requires_approver',
        readonly=True,
        exportable=False,
        help='Whether submitting this draft now would require at least one '
             'approver. A direct pass is False.',
    )
    current_approver_group_id = fields.Many2one(
        comodel_name='res.groups',
        string='Current Approver Group',
        compute='_compute_current_approver_group_id',
    )

    def _compute_approval_request_ids(self):
        for record in self:
            record.approval_request_ids = self.env['custom.approval.request'].search([
                ('res_model', '=', record._name),
                ('res_id', '=', record.id),
            ])

    @api.depends('approval_state')
    def _compute_current_approver_group_id(self):
        for record in self:
            request = record._get_approval_request()
            record.current_approver_group_id = (
                request.current_approver_group_id if request else False
            )

    @api.depends('approval_state', 'current_approver_group_id')
    @api.depends_context('uid')
    def _compute_approval_rights(self):
        for record in self:
            can_review = False
            can_approve = False
            can_reject = False
            if record.id:
                amount = record._get_approval_amount()
                any_one = bool(record._get_any_one_request())
                if any_one:
                    # No review step exists in any-one mode, so the Review
                    # button is never shown. An approver may still veto an
                    # already-approved document, which is why Reject stays
                    # available in the approved state.
                    if record.approval_state in ('pending_approval', 'approved'):
                        eligible = (
                            record.check_user_can_approve(record._name, amount)
                            and record._is_current_approver('approve')
                        )
                        can_approve = eligible and (
                            record.approval_state == 'pending_approval')
                        can_reject = eligible
                elif record.approval_state == 'pending_review':
                    can_review = (
                        record.check_user_can_review(record._name, amount)
                        and record._is_current_approver('review')
                    )
                elif record.approval_state == 'pending_approval':
                    can_approve = (
                        record.check_user_can_approve(record._name, amount)
                        and record._is_current_approver('approve')
                    )
                can_reject = can_reject or can_review or can_approve
            record.approval_can_review = can_review
            record.approval_can_approve = can_approve
            record.approval_can_reject = can_reject

    @api.depends(_approval_requires_approver_depends)
    def _compute_approval_requires_approver(self):
        for record in self:
            record.approval_requires_approver = (
                record._approval_requires_approver())

    def _approval_requires_approver(self):
        """Return whether submitting this document now needs an approver.

        This mirrors :meth:`action_submit_for_review` exactly, with the same
        amount, class, creator-category, rule and action-group helpers, so the
        button can never disagree with the engine. In any-one mode the answer
        is ``bool(required)``: an escalation-only rule is a direct pass and
        returns False. Sequential mode never direct-passes, so it always
        returns True (a non-empty step list needs a reviewer/approver and an
        empty one is the explicit "No approval rule is configured" error).

        Fail-safe: a foreign-currency draft without a rate makes
        :meth:`_get_approval_amount` raise ``UserError``. A form read must not
        raise and the button must stay visible, so that class alone is caught.
        """
        self.ensure_one()
        try:
            amount = self._get_approval_amount()
            document_class = self._get_approval_document_class()
            creator_category = self._get_approval_creator_category()
            rule = self._get_approval_rule(
                self._name, amount, document_class, creator_category)
            if not rule:
                return True
            required, _escalation = self._get_rule_action_groups(
                rule, creator_category)
            if rule.approval_mode != 'any_one':
                return True
            return bool(required)
        except UserError:
            return True

    def write(self, vals):
        """Block direct writes to the workflow-managed approval state.

        Every legitimate transition uses ``sudo()``. User context is never
        trusted, so there is no context key that bypasses this guard.
        """
        if not self:
            return True
        if 'approval_state' in vals and not self.env.su:
            raise UserError(_(
                "Approval state is managed by the approval workflow and "
                "cannot be changed directly."
            ))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Matrix, exception and permission helpers
    # ------------------------------------------------------------------

    def _get_user_approval_category(self):
        """Return the highest approval category of the current user.

        Categories are checked by privilege order: A (BOD), then B
        (Supervisor/Manager/Lead), then C (Engineer/Admin), then D (Engineer).
        Returns None when the user does not belong to any approval category.

        Rights are NOT resolved from this method: a user may hold several
        categories and every right is the union over all of them. It is kept
        for display purposes and for callers that need a single label.
        """
        user = self.env.user
        for category, group_xmlid in self._APPROVAL_CATEGORY_GROUPS:
            if user.has_group(group_xmlid):
                return category
        return None

    def _get_user_approval_categories(self):
        """Return every approval category the current user holds."""
        user = self.env.user
        return [
            category
            for category, group_xmlid in self._APPROVAL_CATEGORY_GROUPS
            if user.has_group(group_xmlid)
        ]

    def _get_user_approval_groups(self):
        """Return the approval category groups the current user holds."""
        user = self.env.user
        groups = self.env['res.groups']
        for _category, group_xmlid in self._APPROVAL_CATEGORY_GROUPS:
            if user.has_group(group_xmlid):
                groups |= self.env.ref(group_xmlid)
        return groups

    def _user_is_approval_system(self):
        """Return True for System / Administrators.

        Members of ``base.group_system`` bypass the category permission
        checks. They are still subject to the eligible-approver set when an
        any-one request is pending, because that set records assignment rather
        than permission.
        """
        return self.env.user.has_group('base.group_system')

    def _get_applicable_rules(self, model_name, amount=None,
                              document_class=None, creator_category=None):
        """Return the matrix rules matching the model and the given filters.

        A ``max_amount`` of 0 means the rule has no upper bound. Amounts are
        expected in company currency. ``document_class`` and
        ``creator_category`` match either their exact value or ``any``, so a
        rule that leaves both at ``any`` keeps matching everything.
        """
        domain = [
            ('model_name', '=', model_name),
            '|', ('company_id', '=', False),
                 ('company_id', 'in', self.env.companies.ids),
        ]
        if amount is not None:
            domain += [
                ('min_amount', '<=', amount),
                '|', ('max_amount', '=', 0.0),
                     ('max_amount', '>=', amount),
            ]
        if document_class:
            domain += [('document_class', 'in', (document_class, 'any'))]
        if creator_category:
            domain += [('creator_category', 'in', (creator_category, 'any'))]
        return self.env['custom.approval.matrix.rule'].sudo().search(domain)

    def _get_approval_rule(self, model_name, amount, document_class=None,
                           creator_category=None):
        """Return the most specific rule for the model, amount and routing.

        Specificity order, highest priority first:

        1. an exact ``creator_category`` before ``any``;
        2. an exact ``document_class`` before ``any``;
        3. the narrowest amount band;
        4. the lowest id, so the result is deterministic.

        ``creator_category=False`` means "the creator holds no category": only
        ``any`` rules may match then, never a creator-specific one.
        ``None`` means "do not filter on the creator" and keeps the two-argument
        call working.
        """
        creator_filter = 'any' if creator_category is False else creator_category
        rules = self._get_applicable_rules(
            model_name, amount, document_class, creator_filter)
        if not rules:
            return rules

        def _sort_key(rule):
            creator_exact = 0 if (
                creator_filter
                and rule.creator_category == creator_filter) else 1
            class_exact = 0 if (
                document_class
                and rule.document_class == document_class) else 1
            span = (rule.max_amount or float('inf')) - rule.min_amount
            return (creator_exact, class_exact, span, rule.id)

        return rules.sorted(key=_sort_key)[:1]

    def _get_category_actions(self, model_name, amount=None):
        """Return the actions granted to the user by matching rules.

        Every category the user holds is considered; the result is the union,
        so holding both A and B grants both sets of actions rather than only
        the highest one.
        """
        actions = set()
        rules = self._get_applicable_rules(model_name, amount)
        for category in self._get_user_approval_categories():
            field_name = self._CATEGORY_ACTION_FIELDS.get(category)
            if not field_name:
                continue
            for action in rules.mapped(field_name):
                if action and action != 'none':
                    actions.add(action)
        return actions

    def _get_user_exceptions(self, model_name, amount):
        """Return the exception rows matching the current user and amount."""
        domain = [
            ('user_id', '=', self.env.user.id),
            ('model_name', '=', model_name),
            '|', ('company_id', '=', False),
                 ('company_id', 'in', self.env.companies.ids),
            ('min_amount', '<=', amount),
            '|', ('max_amount', '=', 0.0),
                 ('max_amount', '>=', amount),
        ]
        return self.env['custom.approval.user.exception'].sudo().search(domain)

    def check_user_can_create(self, model_name, amount=None,
                              document_class=None):
        """Return True if the current user may create the document.

        Rules are matched by model, document class and amount band — not by
        creator, because the creator is the user in question. The right is the
        union over every category the user holds. System / Administrators
        always pass. A user with no approval category has no create right.
        """
        if self._user_is_approval_system():
            return True
        categories = self._get_user_approval_categories()
        if not categories:
            return False
        rules = self._get_applicable_rules(
            model_name, amount, document_class)
        for category in categories:
            field_name = self._CATEGORY_CREATE_FIELDS[category]
            if any(rules.mapped(field_name)):
                return True
        return False

    def check_user_can_review(self, model_name, amount):
        """Return True if the current user may review the model at this amount.

        User exceptions are checked before the category matrix and only grant
        permissions; they never revoke a matrix grant. A user with no approval
        category has no review right, even with an exception row, because
        admission to the workflow is category-based. System / Administrators
        always pass.
        """
        if self._user_is_approval_system():
            return True
        if not self._get_user_approval_categories():
            return False
        if any(self._get_user_exceptions(model_name, amount).mapped('can_review')):
            return True
        actions = self._get_category_actions(model_name, amount)
        return bool(actions & {'review', 'both'})

    def check_user_can_approve(self, model_name, amount):
        """Return True if the current user may approve the model at this amount.

        User exceptions are checked before the category matrix and only grant
        permissions; they never revoke a matrix grant. A user with no approval
        category has no approve right, even with an exception row, because
        admission to the workflow is category-based. System / Administrators
        always pass.
        """
        if self._user_is_approval_system():
            return True
        if not self._get_user_approval_categories():
            return False
        if any(self._get_user_exceptions(model_name, amount).mapped('can_approve')):
            return True
        actions = self._get_category_actions(model_name, amount)
        return bool(actions & {'approve', 'both', 'escalation'})

    def _ensure_can_create(self, model_name):
        if not self.check_user_can_create(model_name):
            raise UserError(_(
                "You are not allowed to create an approval request for %s."
            ) % model_name)
        return True

    def _ensure_can_review(self, model_name, amount):
        if not self.check_user_can_review(model_name, amount):
            raise UserError(_(
                "You are not allowed to review %s for this amount."
            ) % model_name)
        return True

    def _ensure_can_approve(self, model_name, amount):
        if not self.check_user_can_approve(model_name, amount):
            raise UserError(_(
                "You are not allowed to approve %s for this amount."
            ) % model_name)
        return True

    # ------------------------------------------------------------------
    # Workflow helpers
    # ------------------------------------------------------------------

    def _approval_document_error(self):
        """Return a translated reason when the host document is unusable.

        Bridge models override this hook to reject cancelled, completed or
        already-posted documents. The default hook accepts every document.
        """
        return None

    def _ensure_approval_document_usable(self):
        """Raise ``UserError`` when the host document rejects the workflow."""
        self.ensure_one()
        error = self._approval_document_error()
        if error:
            raise UserError(error)
        return True

    def _approval_document_usable(self):
        """Return False only for cancelled or finished host documents.

        The veto war is NOT bounded by the draft state. The client requires
        that a document which has already been processed can still be rejected
        — a Sales Order that has become a Sales Order can still be rejected by
        Category B — so only a cancelled or finished document is final.
        Models without a ``state`` field are always usable.
        """
        self.ensure_one()
        if 'state' not in self._fields:
            return True
        if self._name in ('sale.order', 'purchase.order'):
            return self.state not in ('cancel', 'done')
        if self._name == 'account.move':
            return self.state != 'cancel'
        return True

    def _ensure_any_one_document_usable(self):
        """Raise when an any-one approve or reject can no longer be recorded."""
        self.ensure_one()
        if not self._approval_document_usable():
            raise UserError(_(
                "The document is cancelled or finished, so it can no longer "
                "be approved or rejected."
            ))
        return True

    def _get_step_label(self, action):
        """Return the translated label of a workflow step action."""
        labels = {
            'review': _("Review"),
            'approve': _("Approve"),
            'approved': _("Approved"),
        }
        return labels.get(action, action)

    def _get_submit_message(self, action):
        """Return the chatter note posted when a request is submitted.

        ``_get_step_label`` returns the noun used as a workflow stage name in
        the log view ("Review", "Approve"). Interpolating it into prose gave
        "Submitted for Approve.", so the submit note keeps its own map with
        the matching noun forms.
        """
        messages = {
            'review': _("Submitted for review."),
            'approve': _("Submitted for approval."),
        }
        return messages.get(action, _("Submitted."))

    def _get_log_action_label(self, action):
        """Return the translated label of an audit log action."""
        labels = {
            'submitted': _("Submitted"),
            'reviewed': _("Reviewed"),
            'approved': _("Approved"),
            'rejected': _("Rejected"),
        }
        return labels.get(action, action)

    def _get_approval_state_label(self, state):
        """Return the translated label of an approval state code."""
        labels = {
            'draft': _("Draft"),
            'pending_review': _("Pending Review"),
            'pending_approval': _("Pending Approval"),
            'approved': _("Approved"),
            'rejected': _("Rejected"),
        }
        return labels.get(state, state)

    def _get_approval_document_amount(self):
        """Return the raw document amount in the document's own currency."""
        self.ensure_one()
        for field_name in ('amount_total', 'amount'):
            if field_name in self._fields:
                return self[field_name] or 0.0
        return 0.0

    def _get_approval_conversion_date(self):
        """Return the date the amount is converted at, from the document."""
        self.ensure_one()
        for field_name in ('date_order', 'invoice_date', 'date'):
            if field_name in self._fields and self[field_name]:
                return fields.Date.to_date(self[field_name])
        return fields.Date.context_today(self)

    def _has_currency_rate(self, currency, company, date):
        """Return True when a rate row exists for ``currency`` at or before ``date``.

        Odoo falls back to a 1:1 rate when no row matches, which would compare a
        foreign amount against an IDR threshold as if it were already rupiah.
        This check keeps the engine fail-closed instead.
        """
        return bool(self.env['res.currency.rate'].sudo().search_count([
            ('currency_id', '=', currency.id),
            # Mirror the company scope core uses in res.currency._get_rates.
            ('company_id', 'in', (False, company.root_id.id)),
            ('name', '<=', date),
        ]))

    def _get_approval_amount(self):
        """Return the document amount in COMPANY currency.

        The matrix thresholds are written in IDR, so the amount must be
        converted before it is matched against a rule. When the document is
        already in the company currency the amount is returned unchanged and no
        rate is required.
        """
        self.ensure_one()
        amount = self._get_approval_document_amount()
        company = self._get_approval_company()
        document_currency = self._get_approval_currency()
        company_currency = company.currency_id
        if not document_currency or document_currency == company_currency:
            return amount
        date = self._get_approval_conversion_date()
        if not self._has_currency_rate(document_currency, company, date):
            raise UserError(_(
                "No currency rate is configured for %(currency)s on or before "
                "%(date)s, so the amount cannot be compared with the approval "
                "thresholds. Please maintain Accounting > Configuration > "
                "Currency Rates.",
                currency=document_currency.name,
                date=fields.Date.to_string(date),
            ))
        return document_currency._convert(
            amount, company_currency, company, date)

    def _get_approval_company(self):
        self.ensure_one()
        if 'company_id' in self._fields and self.company_id:
            return self.company_id
        return self.env.company

    def _get_approval_currency(self):
        self.ensure_one()
        if 'currency_id' in self._fields and self.currency_id:
            return self.currency_id
        return self._get_approval_company().currency_id

    def _get_approval_document_class(self):
        """Return the document class used to select the rule.

        ``any`` by default; the bridge overrides it per model (quotation,
        purchase overhead or project, invoice, vendor bill, journal entry).
        """
        self.ensure_one()
        return 'any'

    def _get_highest_category_for_user(self, user):
        """Return the highest approval category ``user`` holds, A first.

        Ordering is A > B > C > D because a BOD must never be treated as an
        Admin-level creator.
        """
        if not user:
            return False
        for category, group_xmlid in self._APPROVAL_CATEGORY_GROUPS:
            if user.has_group(group_xmlid):
                return category
        return False

    def _get_approval_creator_category(self):
        """Return the category of the document's creator.

        ``create_uid`` first; the submitter is only used when the creator
        resolves to no category (imports, ``OdooBot``, the public user).
        Returns ``False`` when neither resolves, which means "no category" and
        therefore no approval rights.
        """
        self.ensure_one()
        category = self._get_highest_category_for_user(self.create_uid)
        if not category:
            category = self._get_highest_category_for_user(self.env.user)
        return category or False

    def _get_approval_request(self, create=False):
        """Return the open approval request of this document, optionally creating it."""
        self.ensure_one()
        Request = self.env['custom.approval.request'].sudo()
        request = Request.search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('state', 'in', ('draft', 'pending_review', 'pending_approval')),
        ], order='id desc', limit=1)
        if request or not create:
            return request
        return Request.create({
            'name': self.display_name,
            'res_model': self._name,
            'res_id': self.id,
            'amount': self._get_approval_amount(),
            'currency_id': self._get_approval_currency().id,
            'company_id': self._get_approval_company().id,
            'requested_by_id': self.env.user.id,
            'state': 'draft',
        })

    def _get_current_approver_group(self):
        """Return the approver group of the open request, bypassing caches."""
        self.ensure_one()
        request = self._get_approval_request()
        return request.current_approver_group_id if request else self.env['res.groups']

    def _get_any_state_request(self):
        """Return the latest request for this document in any state.

        ``_get_approval_request`` only looks at open requests, so it cannot see
        the request again once it has been approved. The any-one veto war needs
        to reach the approved request to allow a later veto.
        """
        self.ensure_one()
        return self.env['custom.approval.request'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
        ], order='id desc', limit=1)

    def _get_any_one_request(self):
        """Return the latest request when it is an any-one request, else empty."""
        self.ensure_one()
        request = self._get_any_state_request()
        if request and request.eligible_group_ids:
            return request
        return self.env['custom.approval.request']

    def _approval_is_still_current(self):
        """Return True when the approved request still matches this document.

        An approval is valid only for the amount and the document class that
        were approved, in the company currency recorded on the request. A
        change of amount invalidates the approval even when the new amount
        stays inside the same rule band and the same approver set: the
        approver approved an amount, not a band. A change of document class
        (for example an overhead PO that later gets a project) invalidates it
        too, because the routing rule would now be a different one.

        The comparison uses a 2-decimal tolerance, so a floating-point or
        currency-fraction difference of 0.001 does not revoke a decision.

        **Decision: invalidation is evaluated at the blocking action**
        (Confirm, Post, Validate), not in ``write()``. A write-time hook would
        fire on every line edit, on mail tracking and on other modules'
        computes, and would grant or revoke approval on a draft that is still
        being typed. The document is only re-checked when the user asks to
        move it past the gate.

        The currency conversion is deliberately not guarded here: a
        foreign-currency document without a rate must keep failing closed with
        the existing "No currency rate is configured" error rather than
        silently treating the approval as current.
        """
        self.ensure_one()
        request = self._get_any_state_request()
        if not request or request.state != 'approved':
            return False
        amount = self._get_approval_amount()
        return (
            float_compare(request.amount, amount, precision_digits=2) == 0
            and request.document_class == self._get_approval_document_class()
        )

    def _format_approval_amount(self, amount):
        """Return ``amount`` with thousands separators and no empty decimals."""
        text = "{:,.2f}".format(amount or 0.0)
        return text[:-3] if text.endswith('.00') else text

    def _invalidate_stale_approval(self):
        """Cancel the stale approved request and return the document to draft.

        The request is moved to ``cancelled`` rather than deleted, so its
        approved amount and log rows survive as audit history. Because
        ``_get_approval_request`` only reuses the three open states, the
        resubmission that follows creates a new request row.

        One chatter line records the old and the new amount. Nothing is posted
        when only the document class changed and the amount is the same. The
        state write uses ``sudo()`` because the mixin write guard blocks direct
        approval-state writes from a normal user.

        This method does not submit. The calling gate falls through to its
        existing draft branch so the normal submit path runs in the same click
        and its direct-pass/return-True behaviour is unchanged.
        """
        self.ensure_one()
        request = self._get_any_state_request()
        if not request or request.state != 'approved':
            return False
        old_amount = request.amount
        new_amount = self._get_approval_amount()
        self._clear_approval_activities()
        request.sudo().write({
            'state': 'cancelled',
            'current_approver_group_id': False,
        })
        self.sudo().write({'approval_state': 'draft'})
        if float_compare(old_amount, new_amount, precision_digits=2) != 0:
            self.sudo().message_post(
                body=_(
                    "Approval invalidated: amount changed from %(old)s to "
                    "%(new)s. Re-submitted for approval.",
                    old=self._format_approval_amount(old_amount),
                    new=self._format_approval_amount(new_amount),
                ),
                subtype_xmlid='mail.mt_note',
                author_id=self.env.user.partner_id.id,
            )
        return True

    def _get_eligible_groups(self, rule, creator_category=None):
        """Return the eligible approver groups for an any-one rule.

        A category is eligible when its rule action is ``approve``,
        ``escalation`` or ``both``. ``review`` on its own grants no approval
        right, and Category D never appears because it has no action field.
        The creator's own category is removed (segregation of duties).
        """
        required, escalation = self._get_rule_action_groups(
            rule, creator_category)
        return required | escalation

    def _get_rule_action_groups(self, rule, creator_category=None):
        """Return ``(required, escalation)`` groups for an any-one rule.

        ``approve`` and ``both`` make a category **required**: at least one
        required category has to approve. ``escalation`` makes a category
        **able** to approve without being required. The creator's own category
        is removed from both sets, so a user never approves their own document.
        """
        required = self.env['res.groups']
        escalation = self.env['res.groups']
        if not rule:
            return required, escalation
        mapping = dict(self._APPROVAL_CATEGORY_GROUPS)
        creator_group = False
        if creator_category and creator_category != 'any':
            creator_group = self.env.ref(mapping[creator_category])
        for category in ('a', 'b', 'c'):
            group = self.env.ref(mapping[category])
            if creator_group and group == creator_group:
                continue
            action = rule[self._CATEGORY_ACTION_FIELDS[category]]
            if action in ('approve', 'both'):
                required |= group
            elif action == 'escalation':
                escalation |= group
        return required, escalation

    def _user_has_step_exception(self, action):
        """Return True if the user has an exception for this step action."""
        amount = self._get_approval_amount()
        exceptions = self._get_user_exceptions(self._name, amount)
        if action == 'review':
            return any(exceptions.mapped('can_review'))
        if action == 'approve':
            return any(exceptions.mapped('can_approve'))
        return False

    def _is_current_approver(self, action):
        """Return True if the user may act for the current step.

        On an any-one request the eligible approver set decides; otherwise the
        legacy single ``current_approver_group_id`` is used, so requests
        created before the mode existed keep resolving exactly as before.
        Group membership is the normal path. A matching user exception grants
        the action even when the user is not in the current approver group.
        """
        self.ensure_one()
        request = self._get_any_one_request()
        if request:
            if self.env.user.all_group_ids & request.eligible_group_ids:
                return True
            return self._user_has_step_exception(action)
        group = self._get_current_approver_group()
        if group and self.env.user in group.sudo().user_ids:
            return True
        return self._user_has_step_exception(action)

    def _ensure_current_approver(self, action):
        if not self._is_current_approver(action):
            raise UserError(_(
                "You are not the current approver for this step."
            ))
        return True

    def _get_approval_steps(self, rule, creator_category=None):
        """Build the approval steps for ``rule``.

        In any-one mode there is exactly one synthetic step whose group value
        is the *set* of eligible approver groups; one approval from any of them
        closes the document. When the required set is empty after segregation
        of duties the caller has to treat the document as a direct pass, which
        ``_get_approval_steps`` signals by returning an empty list.

        In sequential mode categories are evaluated from the lowest to the
        highest privilege (C, then B, then A). A category with action ``both``
        produces a review step followed by an approve step for the same group.
        The sequential path is retained as a legacy mode and is unchanged.
        """
        steps = []
        if not rule:
            return steps
        if rule.approval_mode == 'any_one':
            required, _escalation = self._get_rule_action_groups(
                rule, creator_category)
            if not required:
                return steps
            groups = self._get_eligible_groups(rule, creator_category)
            if groups:
                steps.append(('approve', groups))
            return steps
        groups = dict(self._APPROVAL_CATEGORY_GROUPS)
        for category in ('c', 'b', 'a'):
            action = rule[self._CATEGORY_ACTION_FIELDS[category]]
            if action not in ('review', 'approve', 'both'):
                continue
            group = self.env.ref(groups[category])
            if action in ('review', 'both'):
                steps.append(('review', group))
            if action in ('approve', 'both'):
                steps.append(('approve', group))
        return steps

    def _schedule_approval_activity(self, group_id, request_id):
        """Create one approval To-Do per active member of the approver group."""
        self.ensure_one()
        if not group_id or 'activity_ids' not in self._fields:
            return self.env['mail.activity']
        activity_type = self.env.ref(
            self._ACTIVITY_TYPE_XMLID, raise_if_not_found=False)
        if not activity_type:
            return self.env['mail.activity']
        users = group_id.sudo().user_ids.filtered(lambda user: user.active)
        activities = self.env['mail.activity']
        for user in users:
            activities |= self.with_context(
                lang=user.lang or self.env.lang,
            ).sudo().activity_schedule(
                act_type_xmlid=self._ACTIVITY_TYPE_XMLID,
                user_id=user.id,
                date_deadline=activity_type._get_date_deadline(),
                summary=_("Approval Required"),
                note=_(
                    "Approval required for %(document)s (request #%(request)s).",
                    document=self.display_name,
                    request=request_id.id,
                ),
            )
        return activities

    def _clear_approval_activities(self):
        """Remove automated approval activities for all users of this document."""
        self.ensure_one()
        if 'activity_ids' not in self._fields:
            return False
        return self.sudo().activity_unlink([self._ACTIVITY_TYPE_XMLID])

    def _set_approval_state(self, request, state, group=None):
        self.ensure_one()
        self._clear_approval_activities()
        self.sudo().write({'approval_state': state})
        # An any-one step carries a *set* of eligible groups. That set lives on
        # the request, so the legacy single-group pointer stays empty.
        group_id = group.id if group and len(group) == 1 else False
        request.sudo().write({
            'state': state,
            'current_approver_group_id': group_id,
        })
        if state in ('pending_review', 'pending_approval') and group:
            self._schedule_approval_activity(group, request)

    def _cancel_approval_workflow(self):
        """Reset the approval workflow when the document is cancelled.

        Any state except ``draft`` is reset, not only the two pending states:
        an approved document that is cancelled must not keep an ``approved``
        approval state, otherwise the next draft/confirm cycle would treat it
        as pre-approved and skip the matrix entirely.
        """
        self.ensure_one()
        if self.approval_state == 'draft':
            return False
        request = self._get_approval_request()
        self._clear_approval_activities()
        self.sudo().write({'approval_state': 'draft'})
        if request:
            request.sudo().write({
                'state': 'rejected',
                'current_approver_group_id': False,
            })
            self._log_action(
                request, 'rejected', _("Document cancelled."))
        return True

    def _advance_step(self, request, completed_action):
        """Move to the next sequential step and return its action."""
        self.ensure_one()
        rule = self._get_approval_rule(request.res_model, request.amount)
        if (rule and rule.approval_mode == 'any_one'
                and not request.eligible_group_ids):
            # The rule switched to any-one after this request was created. It
            # has no eligible set, so let its recorded current approver close
            # it instead of stranding it on a step that no longer exists.
            self._set_approval_state(request, 'approved', None)
            return 'approved'
        steps = self._get_approval_steps(rule)
        current_group = request.current_approver_group_id
        current_index = next(
            (
                index
                for index, (action, group) in enumerate(steps)
                if action == completed_action and group == current_group
            ),
            None,
        )
        if current_index is None:
            raise UserError(_(
                "The current approval step is no longer valid. "
                "Please refresh the document and try again."
            ))
        next_index = current_index + 1
        if next_index >= len(steps):
            self._set_approval_state(request, 'approved', None)
            return 'approved'
        next_action, next_group = steps[next_index]
        next_state = 'pending_review' if next_action == 'review' else 'pending_approval'
        self._set_approval_state(request, next_state, next_group)
        return next_action

    def _transition_note(self, action_label, next_action):
        if next_action == 'approved':
            return _("%(action)s; workflow completed.", action=action_label)
        return _(
            "%(action)s; next step: %(step)s.",
            action=action_label,
            step=self._get_step_label(next_action),
        )

    def _get_standing_veto_groups(self, request):
        """Return the eligible groups whose latest verdict is a rejection.

        A veto stands until the same category approves. That is what allows the
        two categories to overrule each other repeatedly without either one
        locking the document.
        """
        self.ensure_one()
        standing = self.env['res.groups']
        verdicts = request.log_ids.filtered(
            lambda log: log.action in ('approved', 'rejected')
        ).sorted('id')
        for group in request.eligible_group_ids:
            last = verdicts.filtered(
                lambda log: group in log.user_id.all_group_ids)[-1:]
            if last and last.action == 'rejected':
                standing |= group
        return standing

    def _get_notification_recipients(self, request, approved_group):
        """Return the users of the *other* eligible categories.

        The acting user and the approving category are never addressed. This is
        separated from the posting so the audience can be asserted directly.
        """
        self.ensure_one()
        others = request.eligible_group_ids - approved_group
        users = others.sudo().mapped('user_ids').filtered('active')
        return users - self.env.user

    def _notify_other_eligible_groups(self, request, approved_group):
        """Tell the *other* eligible categories that the decision is in.

        Two native Odoo channels, no external service:

        * a short ``mail.mt_note`` chatter entry, so the document history reads
          on its own;
        * ``message_notify`` to the other eligible categories, which produces
          both the inbox/bell notification and an e-mail according to each
          user's own notification preference.

        The acting user and the approving category are never addressed.
        """
        self.ensure_one()
        users = self._get_notification_recipients(request, approved_group)
        body = _(
            "Approved by %(user)s. No further approval is required.",
            user=self.env.user.name,
        )
        self.sudo().message_post(
            body=body,
            subtype_xmlid='mail.mt_note',
            author_id=self.env.user.partner_id.id,
        )
        partners = users.mapped('partner_id')
        if not partners:
            return False
        self.sudo().message_notify(
            body=body,
            author_id=self.env.user.partner_id.id,
            partner_ids=partners.ids,
        )
        return True

    def action_open_reject_wizard(self):
        """Open the rejection reason wizard for the current document."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reject'),
            'res_model': 'custom.approval.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_model': self._name,
                'active_id': self.id,
            },
        }

    def _log_action(self, request, action, notes=None):
        self.ensure_one()
        self.env['custom.approval.log'].sudo().create({
            'request_id': request.id,
            'user_id': self.env.user.id,
            'action': action,
            'notes': notes,
        })
        action_label = self._get_log_action_label(action)
        body = _(
            "Approval %(action)s by %(user)s.",
            action=action_label,
            user=self.env.user.name,
        )
        if notes:
            body = f"{body} {notes}"
        self.sudo().message_post(
            body=body,
            subtype_xmlid='mail.mt_note',
            author_id=self.env.user.partner_id.id,
        )

    # ------------------------------------------------------------------
    # State machine actions
    # ------------------------------------------------------------------

    def action_submit_for_review(self):
        """Create/reuse the approval request and enter the first workflow step."""
        self.ensure_one()
        self._ensure_approval_document_usable()
        if self.approval_state != 'draft':
            raise UserError(_("Only documents in draft can be submitted for approval."))
        amount = self._get_approval_amount()
        document_class = self._get_approval_document_class()
        creator_category = self._get_approval_creator_category()
        rule = self._get_approval_rule(
            self._name, amount, document_class, creator_category)
        if not rule:
            raise UserError(_(
                "No approval rule is configured for %(model)s at amount %(amount)s.",
                model=self._name,
                amount=amount,
            ))
        steps = self._get_approval_steps(rule, creator_category)
        if not steps and rule.approval_mode != 'any_one':
            raise UserError(_(
                "No approval rule is configured for %(model)s at amount %(amount)s.",
                model=self._name,
                amount=amount,
            ))
        request = self._get_approval_request(create=True)
        company = self._get_approval_company()
        request.sudo().write({
            'name': self.display_name,
            # ``amount`` is always in company currency; the original document
            # amount and currency are kept beside it for the audit trail.
            'amount': amount,
            'currency_id': company.currency_id.id,
            'document_amount': self._get_approval_document_amount(),
            'document_currency_id': self._get_approval_currency().id,
            'document_class': document_class,
            'creator_category': creator_category or 'any',
            'company_id': company.id,
            'requested_by_id': self.env.user.id,
        })
        self.sudo().write({'rejection_reason': False})
        if rule.approval_mode == 'any_one':
            required, escalation = self._get_rule_action_groups(
                rule, creator_category)
            eligible = required | escalation
            request.sudo().write({
                'eligible_group_ids': [(6, 0, eligible.ids)],
                'approved_by_group_id': False,
            })
            if not required:
                # Direct pass: the rule matched but no category is required to
                # approve. Escalation categories keep the right to veto later.
                request.sudo().write({
                    'state': 'approved',
                    'current_approver_group_id': False,
                })
                self._clear_approval_activities()
                self.sudo().write({'approval_state': 'approved'})
                self._log_action(
                    request, 'submitted',
                    _("Submitted and approved; no approver is required for "
                      "this document."),
                )
                return True
            self._set_approval_state(request, 'pending_approval', eligible)
            self._log_action(
                request, 'submitted',
                self._get_submit_message('approve'),
            )
            return True
        first_action, first_group = steps[0]
        state = 'pending_review' if first_action == 'review' else 'pending_approval'
        self._set_approval_state(request, state, first_group)
        self._log_action(
            request, 'submitted',
            self._get_submit_message(first_action),
        )
        return True

    def action_review(self):
        """Complete the current review step and move to the next step."""
        self.ensure_one()
        self._ensure_approval_document_usable()
        if self.approval_state != 'pending_review':
            raise UserError(_("Only documents pending review can be reviewed."))
        request = self._get_approval_request()
        if not request:
            raise UserError(_("No open approval request was found for this document."))
        self._ensure_can_review(request.res_model, request.amount)
        self._ensure_current_approver('review')
        next_action = self._advance_step(request, 'review')
        self._log_action(
            request, 'reviewed',
            self._transition_note(_("Reviewed"), next_action),
        )
        return True

    def action_approve(self):
        """Complete the current approval step and move to the next step."""
        self.ensure_one()
        any_one_request = self._get_any_one_request()
        if any_one_request:
            return self._action_approve_any_one(any_one_request)
        self._ensure_approval_document_usable()
        request = self._get_approval_request()
        if self.approval_state != 'pending_approval':
            raise UserError(_("Only documents pending approval can be approved."))
        if not request:
            raise UserError(_("No open approval request was found for this document."))
        self._ensure_can_approve(request.res_model, request.amount)
        self._ensure_current_approver('approve')
        next_action = self._advance_step(request, 'approve')
        self._log_action(
            request, 'approved',
            self._transition_note(_("Approved"), next_action),
        )
        return True

    def _action_approve_any_one(self, request):
        """Close the document on a single approval from an eligible category."""
        self.ensure_one()
        self._ensure_any_one_document_usable()
        if self.approval_state not in ('pending_approval', 'approved'):
            raise UserError(_("Only documents pending approval can be approved."))
        self._ensure_can_approve(request.res_model, request.amount)
        self._ensure_current_approver('approve')
        approved_group = (
            self._get_user_approval_groups() & request.eligible_group_ids)[:1]
        self._clear_approval_activities()
        self.sudo().write({'approval_state': 'approved'})
        request.sudo().write({
            'state': 'approved',
            'current_approver_group_id': False,
            'approved_by_group_id': approved_group.id if approved_group else False,
        })
        self._log_action(request, 'approved', _("Approved."))
        self._notify_other_eligible_groups(request, approved_group)
        return True

    def action_reject(self):
        """Reject the document, log the reason and return the document to draft."""
        self.ensure_one()
        any_one_request = self._get_any_one_request()
        if any_one_request:
            return self._action_reject_any_one(any_one_request)
        self._ensure_approval_document_usable()
        request = self._get_approval_request()
        if self.approval_state not in ('pending_review', 'pending_approval'):
            raise UserError(_("Only documents pending review or approval can be rejected."))
        if not self.rejection_reason:
            raise UserError(_("Please provide a rejection reason."))
        if not request:
            raise UserError(_("No open approval request was found for this document."))
        if self.approval_state == 'pending_review':
            self._ensure_can_review(request.res_model, request.amount)
        else:
            self._ensure_can_approve(request.res_model, request.amount)
        self._ensure_current_approver(
            'review' if self.approval_state == 'pending_review' else 'approve')
        self._clear_approval_activities()
        request.sudo().write({
            'state': 'rejected',
            'current_approver_group_id': False,
        })
        self.sudo().write({'approval_state': 'draft'})
        self._log_action(request, 'rejected', self.rejection_reason)
        return True

    def _action_reject_any_one(self, request):
        """Record a veto and keep the document open for the other category.

        The document only falls back to draft when every eligible category has
        a standing veto and nobody has approved.
        """
        self.ensure_one()
        self._ensure_any_one_document_usable()
        if self.approval_state not in ('pending_approval', 'approved'):
            raise UserError(_(
                "Only documents pending approval can be approved or rejected."))
        if not self.rejection_reason:
            raise UserError(_("Please provide a rejection reason."))
        self._ensure_can_approve(request.res_model, request.amount)
        self._ensure_current_approver('approve')
        self._log_action(request, 'rejected', self.rejection_reason)
        standing = self._get_standing_veto_groups(request)
        self._clear_approval_activities()
        if len(standing) >= len(request.eligible_group_ids):
            request.sudo().write({
                'state': 'rejected',
                'current_approver_group_id': False,
                'approved_by_group_id': False,
            })
            self.sudo().write({'approval_state': 'draft'})
            return True
        request.sudo().write({
            'state': 'pending_approval',
            'current_approver_group_id': False,
            'approved_by_group_id': False,
        })
        self.sudo().write({'approval_state': 'pending_approval'})
        # Re-ask only the categories that have not vetoed.
        pending = request.eligible_group_ids - standing
        if pending:
            self._schedule_approval_activity(pending, request)
        return True

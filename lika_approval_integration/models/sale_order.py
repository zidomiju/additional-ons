from odoo import _, api, models
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 'custom.approval.mixin']

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        for vals in vals_list:
            # The amount is not computable before the record exists, so the
            # gate is class-aware only; the amount band is applied at submit.
            # A category that may create the lower band may therefore create
            # the higher band too, and the higher band's approval is still
            # enforced at submit. This is the intended AM-3a behaviour.
            if not self.check_user_can_create(
                    'sale.order', document_class='quotation'):
                raise UserError(_(
                    "You are not allowed to create Sales orders."))
        return super().create(vals_list)

    def action_submit_for_approval(self):
        """Backend entry point for the future UI button."""
        self.ensure_one()
        return self.action_submit_for_review()

    def _approval_document_error(self):
        """Reject workflow actions on cancelled or completed orders."""
        self.ensure_one()
        if self.state in ('cancel', 'done'):
            return _("This order is cancelled or completed.")
        return super()._approval_document_error()

    def _get_approval_document_class(self):
        """Quotations and order acknowledgements share one class.

        Client answer Q5 (2026-11-18): an Order Acknowledgement IS the Sales
        Order, so matrix rows 5-6 collapse into rows 3-4 and there is no
        separate class for it.
        """
        return 'quotation'

    def _ensure_approval_before_confirm(self):
        self.ensure_one()
        if self.approval_state == 'approved':
            if self._approval_is_still_current():
                return None
            # The approved amount or class no longer matches the document.
            # Cancel the stale request and fall through to the draft branch so
            # the normal submit path runs in the same click.
            self._invalidate_stale_approval()
        if self.approval_state == 'rejected':
            self.sudo().write({'approval_state': 'draft'})
        if self.approval_state == 'draft':
            self.action_submit_for_review()
            if self.approval_state == 'approved':
                # Direct pass: no approver is required, so the confirmation
                # continues in the same click.
                return None
            # The approval request has just been saved by the submit call, so
            # returning True (instead of a notification action) lets the client
            # reload the form and show the updated approval statusbar. The
            # chatter already carries the "submitted for approval" line.
            return True
        raise UserError(_(
            "This order requires approval. Current state: %(state)s",
            state=self._get_approval_state_label(self.approval_state),
        ))

    def action_confirm(self):
        for order in self:
            should_reload = order._ensure_approval_before_confirm()
            if should_reload:
                return should_reload
        # Runs lika_so_validation, sale_blanket_order and the core method.
        return super().action_confirm()

    def action_cancel(self):
        for order in self:
            order._cancel_approval_workflow()
        return super().action_cancel()

    def action_draft(self):
        # Reset to draft in core returns the order to 'draft'; the approval
        # state must follow, or a previously approved order would come back
        # pre-approved and skip the matrix on the next confirmation.
        for order in self:
            order.sudo().write({'approval_state': 'draft'})
        return super().action_draft()

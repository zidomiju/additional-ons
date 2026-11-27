from odoo import _, api, models
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _name = 'account.payment'
    _inherit = ['account.payment', 'custom.approval.mixin']

    # D18: no create gate. A finance user may still save a draft payment;
    # posting it gates approval. When point_of_sale is ever installed, a POS
    # session posts payments as a cashier with no category and must be
    # exempted; that code is deliberately not shipped while pos is not
    # installed anywhere (see FOLLOW-UPS.md).

    def _get_approval_document_class(self):
        self.ensure_one()
        return 'payment'

    def _approval_document_error(self):
        """Reject workflow actions on anything but a draft payment."""
        self.ensure_one()
        if self.state != 'draft':
            return _("Only draft payments can use the approval workflow.")
        return super()._approval_document_error()

    def _ensure_approval_before_post(self):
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
                # Direct pass: no approver is required, so the posting
                # continues in the same click.
                return None
            # Returning True reloads the form so the approval statusbar shows
            # the new state; the request is already persisted by the submit
            # call and the chatter already carries the confirmation line.
            return True
        raise UserError(_(
            "This payment requires approval. Current state: %(state)s",
            state=self._get_approval_state_label(self.approval_state),
        ))

    def action_post(self):
        for payment in self:
            if payment.state == 'draft':
                should_reload = payment._ensure_approval_before_post()
                if should_reload:
                    return should_reload
        # Runs the core action_post (draft -> in_process, then paid for cash).
        return super().action_post()

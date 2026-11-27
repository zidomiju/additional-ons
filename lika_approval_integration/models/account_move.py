from odoo import _, api, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'custom.approval.mixin']

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        for vals in vals_list:
            move_type = vals.get('move_type', 'entry')
            if move_type in ('out_invoice', 'out_refund'):
                document_class = 'invoice'
            elif move_type in ('in_invoice', 'in_refund'):
                document_class = 'vendor_bill'
            else:
                document_class = 'journal_entry'
            # The amount is not computable before the record exists, so the
            # gate is class-aware only; the amount band is applied at submit.
            if not self.check_user_can_create(
                    'account.move', document_class=document_class):
                raise UserError(_(
                    "You are not allowed to create Finance records."))
        return super().create(vals_list)

    def _get_approval_document_class(self):
        """Split journal entries into invoice, vendor bill and the rest."""
        self.ensure_one()
        if self.move_type in ('out_invoice', 'out_refund'):
            return 'invoice'
        if self.move_type in ('in_invoice', 'in_refund'):
            return 'vendor_bill'
        return 'journal_entry'

    def action_submit_for_approval(self):
        """Backend entry point for the future UI button."""
        self.ensure_one()
        return self.action_submit_for_review()

    def _approval_document_error(self):
        """Reject workflow actions on anything but a draft journal entry."""
        self.ensure_one()
        if self.state != 'draft':
            return _(
                "Only draft journal entries can use the approval workflow.")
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
            "This journal entry requires approval. Current state: %(state)s",
            state=self._get_approval_state_label(self.approval_state),
        ))

    def action_post(self):
        for move in self:
            if move.state == 'draft':
                should_reload = move._ensure_approval_before_post()
                if should_reload:
                    return should_reload
        # Runs the core action_post and the production sequence modules.
        return super().action_post()

    def button_cancel(self):
        for move in self:
            move._cancel_approval_workflow()
        return super().button_cancel()

    def button_draft(self):
        # Core resets the entry to draft (also from 'cancel' and, via
        # button_cancel, from 'posted'); the approval state must be reset with
        # it or a previously approved entry would be posted again unapproved.
        for move in self:
            move.sudo().write({'approval_state': 'draft'})
        return super().button_draft()

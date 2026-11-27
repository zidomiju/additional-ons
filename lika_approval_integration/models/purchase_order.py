from odoo import _, api, models
from odoo.exceptions import UserError


class PurchaseOrder(models.Model):
    _name = 'purchase.order'
    _inherit = ['purchase.order', 'custom.approval.mixin']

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
            is_project = bool(
                vals.get('project_id')
                or vals.get('project_number'))
            document_class = (
                'purchase_project' if is_project else 'purchase_overhead')
            if not self.check_user_can_create(
                    'purchase.order', document_class=document_class):
                raise UserError(_(
                    "You are not allowed to create Purchase orders of this type."))
        return super().create(vals_list)

    def action_submit_for_approval(self):
        """Backend entry point for the future UI button."""
        self.ensure_one()
        return self.action_submit_for_review()

    def _approval_document_error(self):
        """Reject workflow actions on cancelled or completed orders."""
        self.ensure_one()
        if self.state in ('cancel', 'done'):
            return _("This purchase order is cancelled or completed.")
        return super()._approval_document_error()

    def _get_approval_document_class(self):
        """Split purchase orders into project and overhead.

        A project is considered linked when ``project_id`` is set, or — as a
        fallback for databases without ``project_purchase`` — when
        ``project_number`` ("Internal Ref", now a ``sale.order`` reference) is
        set. Both fields belong to other modules, so they are guarded.
        """
        self.ensure_one()
        if 'project_id' in self._fields and self.project_id:
            return 'purchase_project'
        if 'project_number' in self._fields and self.project_number:
            return 'purchase_project'
        return 'purchase_overhead'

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
            # Returning True reloads the form so the approval statusbar shows
            # the new state; the request is already persisted by the submit
            # call and the chatter already carries the confirmation line.
            return True
        raise UserError(_(
            "This purchase order requires approval. Current state: %(state)s",
            state=self._get_approval_state_label(self.approval_state),
        ))

    def button_confirm(self):
        for order in self:
            should_reload = order._ensure_approval_before_confirm()
            if should_reload:
                return should_reload
        # Core handles the state transition, including 'to approve' when
        # purchase double validation is enabled.
        return super().button_confirm()

    def button_cancel(self):
        for order in self:
            order._cancel_approval_workflow()
        return super().button_cancel()

    def button_draft(self):
        # Core resets the PO to draft; the approval state must be reset too, or
        # a previously approved PO would be re-confirmed without approval.
        for order in self:
            order.sudo().write({'approval_state': 'draft'})
        return super().button_draft()

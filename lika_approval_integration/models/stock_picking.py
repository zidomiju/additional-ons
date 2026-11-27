from odoo import _, api, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _name = 'stock.picking'
    _inherit = ['stock.picking', 'custom.approval.mixin']

    # D17: no create gate. Procurement creates pickings under sudo
    # (stock/stock_rule.py), so a create gate never fires for the real flow;
    # the human Validate is where stock is consumed, and that is the gate.

    def _get_approval_document_class(self):
        self.ensure_one()
        return 'delivery'

    def _get_approval_creator_category(self):
        # D17: the picking's create_uid is the OdooBot/sudo procurement user,
        # so the creator dimension resolves to the current user (the validator)
        # instead of the procurement user.
        self.ensure_one()
        category = self._get_highest_category_for_user(self.env.user)
        return category or False

    def _approval_document_error(self):
        """Reject workflow actions on cancelled or completed transfers."""
        self.ensure_one()
        if self.state in ('cancel', 'done'):
            return _("This transfer is cancelled or completed.")
        return super()._approval_document_error()

    def _ensure_approval_before_validate(self):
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
                # Direct pass: no approver is required, so the validation
                # continues in the same click.
                return None
            # Returning True reloads the form so the approval statusbar shows
            # the new state; the request is already persisted by the submit
            # call and the chatter already carries the confirmation line.
            return True
        raise UserError(_(
            "This delivery order requires approval. Current state: %(state)s",
            state=self._get_approval_state_label(self.approval_state),
        ))

    def button_validate(self):
        # D17: only outgoing deliveries are gated. Internal and incoming
        # transfers validate exactly as before.
        for picking in self:
            if picking.picking_type_id.code == 'outgoing':
                should_reload = picking._ensure_approval_before_validate()
                if should_reload:
                    return should_reload
        return super().button_validate()

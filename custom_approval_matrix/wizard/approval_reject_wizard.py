from odoo import _, fields, models
from odoo.exceptions import UserError


class CustomApprovalRejectWizard(models.TransientModel):
    _name = 'custom.approval.reject.wizard'
    _description = 'Approval Rejection Wizard'

    rejection_reason = fields.Text(
        string='Rejection Reason',
        required=True,
    )

    def action_confirm_reject(self):
        self.ensure_one()
        active_model = self.env.context.get('active_model')
        active_id = self.env.context.get('active_id')
        if not active_model or not active_id:
            raise UserError(_("No document was selected for rejection."))
        if active_model not in self.env:
            raise UserError(_("The selected document model is not available."))
        record = self.env[active_model].browse(active_id)
        if not record.exists():
            raise UserError(_("The selected document no longer exists."))
        if not hasattr(record, 'action_reject'):
            raise UserError(_("This document does not support approval rejection."))
        record.sudo().write({'rejection_reason': self.rejection_reason})
        record.action_reject()
        return {'type': 'ir.actions.act_window_close'}

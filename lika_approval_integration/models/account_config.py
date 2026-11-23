from odoo import _, api, models
from odoo.exceptions import UserError


class AccountAccount(models.Model):
    _name = 'account.account'
    _inherit = ['account.account', 'custom.approval.mixin']

    # D22: create-right only. Chart/company setup and -u data load are sudo and
    # unaffected. There is no approver for a configuration record, so the
    # sheet's "Mandatory (C)" reduces to a create-right and there is no submit,
    # approve or view wiring here. The inherited approval_state stays inert.

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        if not self.check_user_can_create(
                'account.account', document_class='account'):
            raise UserError(_(
                "You are not allowed to create this configuration record."))
        return super().create(vals_list)


class AccountJournal(models.Model):
    _name = 'account.journal'
    _inherit = ['account.journal', 'custom.approval.mixin']

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        if not self.check_user_can_create(
                'account.journal', document_class='journal'):
            raise UserError(_(
                "You are not allowed to create this configuration record."))
        return super().create(vals_list)

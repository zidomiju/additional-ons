from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import ApprovalTestCommon

ENGINE_MODEL = 'custom.approval.document'


@tagged('post_install', '-at_install')
class TestRejectWizard(ApprovalTestCommon):
    """Rejection reason wizard: target, confirmation and permissions."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Category B can review, so a B user reaches the current-approver
        # check instead of failing earlier on the matrix rights check.
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='review', c='review',
            mode='sequential')

    def _open_wizard(self, document, reason='', user=None):
        return self.env['custom.approval.reject.wizard'].with_user(
            user or self.user_c,
        ).with_context(
            active_model=document._name,
            active_id=document.id,
        ).create({'rejection_reason': reason})

    def test_action_open_reject_wizard_targets_document(self):
        document = self._create_document()

        result = document.with_user(self.user_c).action_open_reject_wizard()

        self.assertEqual(result['type'], 'ir.actions.act_window')
        self.assertEqual(result['res_model'], 'custom.approval.reject.wizard')
        self.assertEqual(result['view_mode'], 'form')
        self.assertEqual(result['target'], 'new')
        self.assertEqual(result['context']['active_model'], document._name)
        self.assertEqual(result['context']['active_id'], document.id)

    def test_confirm_reject_writes_reason_and_rejects(self):
        document = self._create_document()
        self._submit(document)
        wizard = self._open_wizard(document, 'Budget not approved')

        result = wizard.action_confirm_reject()

        self.assertEqual(result['type'], 'ir.actions.act_window_close')
        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'draft')
        self.assertEqual(document.rejection_reason, 'Budget not approved')
        self.assertEqual(request.state, 'rejected')
        rejected = request.log_ids.filtered(
            lambda log: log.action == 'rejected')
        self.assertEqual(rejected.notes, 'Budget not approved')

    def test_non_current_approver_cannot_confirm_reject(self):
        document = self._create_document()
        self._submit(document)
        wizard = self._open_wizard(document, 'Not mine to reject',
                                   user=self.user_b)

        with self.assertRaisesRegex(UserError, "not the current approver"):
            wizard.action_confirm_reject()

        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'pending_review')
        self.assertEqual(self._request_for(document).state, 'pending_review')

    def test_reason_is_required(self):
        field = self.env['custom.approval.reject.wizard'].fields_get(
            ['rejection_reason'])['rejection_reason']
        self.assertTrue(field['required'])

        document = self._create_document()
        self._submit(document)
        wizard = self._open_wizard(document)

        with self.assertRaisesRegex(UserError, "Please provide a rejection reason"):
            wizard.action_confirm_reject()

        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'pending_review')

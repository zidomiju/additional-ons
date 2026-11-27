from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import ApprovalTestCommon

ENGINE_MODEL = 'custom.approval.document'


@tagged('post_install', '-at_install')
class TestApprovalSecurity(ApprovalTestCommon):
    """Access control and state-write hardening."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', c='review', mode='sequential')
        cls.sale_rule = cls._create_rule(
            'sale.order', 0.0, 0.0, a='approve', c='review', mode='sequential')
        cls.account_rule = cls._create_rule(
            'account.move', 0.0, 0.0, a='approve', c='review',
            can_create=False, mode='sequential')
        cls.finance_user = new_test_user(
            cls.env,
            login='p7_finance',
            name='P7 Finance',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_c,'
                'account.group_account_invoice'
            ),
            initials='PF',
            lang='en_US',
        )
        cls.purchase_user = new_test_user(
            cls.env,
            login='p7_security_purchase',
            name='P7 Security Purchase',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_c,'
                'purchase.group_purchase_user'
            ),
            initials='PU',
            lang='en_US',
        )
        cls.system_user = new_test_user(
            cls.env,
            login='p7_system',
            name='P7 System',
            groups='base.group_system',
            initials='PY',
            lang='en_US',
        )

    def test_category_c_cannot_read_other_users_requests(self):
        request = self.env['custom.approval.request'].sudo().create({
            'name': 'Other user request',
            'res_model': ENGINE_MODEL,
            'res_id': 999999,
            'state': 'pending_review',
            'current_approver_group_id': self.category_a.id,
            'requested_by_id': self.user_b.id,
            'amount': 100.0,
            'currency_id': self.currency.id,
            'company_id': self.company.id,
        })
        Request = self.env['custom.approval.request']

        self.assertFalse(Request.with_user(self.user_c).search([
            ('id', '=', request.id),
        ]))
        self.assertTrue(Request.with_user(self.user_b).search([
            ('id', '=', request.id),
        ]))
        self.assertTrue(Request.with_user(self.user_a).search([
            ('id', '=', request.id),
        ]))

    def test_category_c_can_read_requests_where_it_is_eligible(self):
        request = self.env['custom.approval.request'].sudo().create({
            'name': 'Any one request',
            'res_model': ENGINE_MODEL,
            'res_id': 999999,
            'state': 'pending_approval',
            'eligible_group_ids': [(6, 0, self.category_c.ids)],
            'requested_by_id': self.user_b.id,
            'amount': 100.0,
            'currency_id': self.currency.id,
            'company_id': self.company.id,
        })
        Request = self.env['custom.approval.request']

        self.assertFalse(request.current_approver_group_id)
        self.assertTrue(Request.with_user(self.user_c).search([
            ('id', '=', request.id),
        ]))
        self.assertTrue(Request.with_user(self.user_a).search([
            ('id', '=', request.id),
        ]))

    def test_direct_approval_state_write_is_blocked(self):
        order = self._create_sale_order(user=self.user_c)
        with self.assertRaisesRegex(
                UserError, "Approval state is managed by the approval workflow"):
            order.with_user(self.user_c).write({'approval_state': 'approved'})
        self.assertEqual(order.approval_state, 'draft')

    def test_direct_approval_state_write_is_blocked_on_account_move(self):
        move = self._create_move()
        with self.assertRaisesRegex(
                UserError, "Approval state is managed by the approval workflow"):
            move.with_user(self.finance_user).write({'approval_state': 'approved'})
        self.assertEqual(move.approval_state, 'draft')

    def test_direct_approval_state_write_is_blocked_on_purchase_order(self):
        order = self._create_purchase_order()
        with self.assertRaisesRegex(
                UserError, "Approval state is managed by the approval workflow"):
            order.with_user(self.purchase_user).write(
                {'approval_state': 'approved'})
        self.assertEqual(order.approval_state, 'draft')

    def test_empty_recordset_write_is_a_noop(self):
        orders = self.env['sale.order'].with_user(self.user_c).browse([])
        self.assertTrue(orders.write({'approval_state': 'approved'}))

    def test_normal_workflow_still_writes_state(self):
        order = self._create_sale_order(user=self.user_c)
        self.assertTrue(order.with_user(self.user_c).action_submit_for_review())
        self.assertEqual(order.approval_state, 'pending_review')

        self.assertTrue(order.with_user(self.user_c).action_review())
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertEqual(order.current_approver_group_id, self.category_a)

        self.assertTrue(order.with_user(self.user_a).action_approve())
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')

    def test_terminal_document_cannot_be_submitted(self):
        order = self._create_sale_order(user=self.user_c)
        order.sudo().action_cancel()
        self.assertEqual(order.state, 'cancel')

        with self.assertRaisesRegex(UserError, "cancelled or completed"):
            order.with_user(self.user_c).action_submit_for_review()

        self.assertFalse(self._request_for(order))
        self.assertFalse(order.sudo().activity_ids)

    def test_terminal_document_blocks_all_workflow_actions(self):
        order = self._create_sale_order(user=self.user_c)
        self._submit(order)
        order.sudo().action_cancel()
        order.invalidate_recordset()

        for method_name in ('action_review', 'action_approve', 'action_reject'):
            with self.assertRaisesRegex(UserError, "cancelled or completed"):
                getattr(order.with_user(self.user_c), method_name)()

    def test_skip_approval_matrix_context_no_longer_bypasses(self):
        Move = self.env['account.move'].with_user(self.finance_user)
        with self.assertRaisesRegex(
                UserError, "not allowed to create Finance records"):
            Move.with_context(skip_approval_matrix=True).create(
                self._move_vals())

        move = self.env['account.move'].sudo().create(self._move_vals())
        self.assertTrue(move.exists())

    def test_request_and_log_are_read_only_for_categories(self):
        document = self._create_document()
        self._submit(document)
        request = self._request_for(document)
        log = request.log_ids[0]

        # Read-only access still works for the UI.
        self.assertTrue(request.with_user(self.user_c).read(['name', 'state']))
        self.assertTrue(log.with_user(self.user_c).read(['action', 'notes']))
        self.assertTrue(request.with_user(self.user_a).read(
            ['name', 'state']))

        with self.assertRaises(AccessError):
            request.with_user(self.user_c).write({'name': 'Tampered'})
        with self.assertRaises(AccessError):
            self.env['custom.approval.request'].with_user(
                self.user_c).create({
                    'name': 'Forged',
                    'res_model': ENGINE_MODEL,
                    'res_id': 1,
                    'currency_id': self.currency.id,
                    'company_id': self.company.id,
                })
        with self.assertRaises(AccessError):
            log.with_user(self.user_c).write({'notes': 'Tampered'})
        with self.assertRaises(AccessError):
            self.env['custom.approval.log'].with_user(self.user_c).create({
                'request_id': request.id,
                'user_id': self.user_c.id,
                'action': 'approved',
            })

    def test_categories_a_and_b_cannot_write_or_create_requests_and_logs(self):
        document = self._create_document()
        self._submit(document)
        request = self._request_for(document)
        log = request.log_ids[0]
        forged_request = {
            'name': 'Forged',
            'res_model': ENGINE_MODEL,
            'res_id': 1,
            'currency_id': self.currency.id,
            'company_id': self.company.id,
        }
        forged_log = {
            'request_id': request.id,
            'user_id': self.user_c.id,
            'action': 'approved',
        }

        for user in (self.user_a, self.user_b):
            with self.assertRaises(AccessError):
                request.with_user(user).write({'name': 'Tampered'})
            with self.assertRaises(AccessError):
                self.env['custom.approval.request'].with_user(
                    user).create(forged_request)
            with self.assertRaises(AccessError):
                log.with_user(user).write({'notes': 'Tampered'})
            with self.assertRaises(AccessError):
                self.env['custom.approval.log'].with_user(user).create(forged_log)

    def test_system_group_can_write_and_create_requests_and_logs(self):
        request = self.env['custom.approval.request'].with_user(
            self.system_user).create({
                'name': 'System request',
                'res_model': ENGINE_MODEL,
                'res_id': 1,
                'currency_id': self.currency.id,
                'company_id': self.company.id,
            })
        self.assertTrue(request.exists())
        self.assertTrue(request.with_user(self.system_user).write(
            {'name': 'System request updated'}))

        log = self.env['custom.approval.log'].with_user(
            self.system_user).create({
                'request_id': request.id,
                'user_id': self.system_user.id,
                'action': 'submitted',
            })
        self.assertTrue(log.exists())
        self.assertTrue(log.with_user(self.system_user).write(
            {'notes': 'System log updated'}))

    def test_workflow_passes_with_tightened_acl(self):
        document = self._create_document()
        self._submit(document)
        self.assertTrue(document.with_user(self.user_c).action_review())
        self.assertTrue(document.with_user(self.user_a).action_approve())
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')

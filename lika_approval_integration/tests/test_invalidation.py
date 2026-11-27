from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.custom_approval_matrix.tests.common import ApprovalTestCommon


@tagged('post_install', '-at_install')
class TestApprovalInvalidation(ApprovalTestCommon):
    """An approval is valid for the approved amount and class, not the band.

    The seeded client matrix is the subject, so rules are never unlinked here.
    Every gate (Confirm, Post, Validate) must re-check the approved request at
    the blocking action: a changed amount or document class cancels the old
    request, falls through to the normal submit path and either continues on a
    direct pass or reloads at Pending Approval.
    """

    _unlink_rules = False

    REF = 'lika_approval_integration.rule_'
    M = 1000000.0

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._create_account_fixtures()
        cls.usd = cls.env['res.currency'].search(
            [('name', '=', 'USD')], limit=1)
        cls.project = cls.env['project.project'].sudo().create({
            'name': 'Approval invalidation project',
        })
        cls.warehouse = cls.env.ref('stock.warehouse0')
        stock_user = cls.env.ref('stock.group_stock_user')
        for user in (cls.user_a, cls.user_b, cls.user_c):
            user.sudo().write({'group_ids': [(4, stock_user.id)]})
        cls.bank_journal = cls.env['account.journal'].sudo().create({
            'name': 'P7 Invalidation Bank',
            'type': 'bank',
            'code': 'P7IB',
            'company_id': cls.company.id,
        })
        invoice_group = cls.env.ref('account.group_account_invoice')
        for user in (cls.user_a, cls.user_b, cls.user_c):
            user.sudo().write({'group_ids': [(4, invoice_group.id)]})

    def setUp(self):
        super().setUp()
        self.env['res.currency.rate'].sudo().search([
            ('currency_id', '=', self.usd.id),
        ]).unlink()

    # -- helpers ---------------------------------------------------------

    def _attach(self, document, name='PO_invalidation.txt'):
        self.env['ir.attachment'].sudo().create({
            'name': name,
            'res_model': document._name,
            'res_id': document.id,
            'datas': 'SU5WQUxJREFUSU9O',
        })

    def _requests(self, document):
        return self.env['custom.approval.request'].sudo().search([
            ('res_model', '=', document._name),
            ('res_id', '=', document.id),
        ], order='id')

    def _chatter(self, document):
        return ' '.join(document.sudo().message_ids.mapped('body'))

    def _quotation(self, amount, creator):
        return self._create_sale_order(
            amount=amount, creator=creator, user=creator, no_tax=True)

    def _approve(self, document, user):
        self.assertTrue(document.with_user(user).action_approve())
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')

    def _rate(self, units_per_usd, date='2026-06-01'):
        """Create a USD rate expressed as "how many IDR one USD buys"."""
        return self.env['res.currency.rate'].sudo().create({
            'currency_id': self.usd.id,
            'company_id': False,
            'rate': 1.0 / units_per_usd,
            'name': date,
        })

    def _create_delivery(self):
        picking_type = self.warehouse.out_type_id
        picking = self.env['stock.picking'].sudo().create({
            'picking_type_id': picking_type.id,
            'location_id': picking_type.default_location_src_id.id,
            'location_dest_id': picking_type.default_location_dest_id.id,
            'move_ids': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 1.0,
                'product_uom': self.product.uom_id.id,
                'location_id': picking_type.default_location_src_id.id,
                'location_dest_id': picking_type.default_location_dest_id.id,
            })],
        })
        picking.action_confirm()
        picking.action_assign()
        return picking

    def _create_payment(self, amount):
        return self.env['account.payment'].with_user(self.user_c).create({
            'amount': amount,
            'payment_type': 'inbound',
            'partner_type': 'customer',
            'partner_id': self.partner.id,
            'journal_id': self.bank_journal.id,
        })

    # -- 1. amount change above the band --------------------------------

    def test_sale_amount_change_cancels_and_resubmits_for_the_new_band(self):
        order = self._quotation(200 * self.M, self.user_c)
        self._attach(order)
        self.assertIs(order.with_user(self.user_c).action_confirm(), True)
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')

        old_request = self._request_for(order)
        self.assertEqual(
            old_request.eligible_group_ids,
            self.category_a | self.category_b)
        self._approve(order, self.user_b)
        self.assertAlmostEqual(old_request.amount, 200 * self.M, places=2)

        order.order_line[:1].write({'price_unit': 400 * self.M})
        order.invalidate_recordset()
        self.assertAlmostEqual(order.amount_total, 400 * self.M, places=2)

        self.assertIs(order.with_user(self.user_c).action_confirm(), True)
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertNotEqual(order.state, 'sale')

        old_request.invalidate_recordset()
        self.assertEqual(old_request.state, 'cancelled')
        self.assertAlmostEqual(old_request.amount, 200 * self.M, places=2)
        # The approved log row survives on the cancelled request as audit.
        self.assertTrue(old_request.log_ids.filtered(
            lambda log: log.action == 'approved'))

        new_request = self._request_for(order)
        self.assertNotEqual(new_request, old_request)
        self.assertEqual(new_request.state, 'pending_approval')
        self.assertAlmostEqual(new_request.amount, 400 * self.M, places=2)
        # Above 300M only Category A is required; B is no longer eligible.
        self.assertEqual(new_request.eligible_group_ids, self.category_a)

        self.assertIn(
            'Approval invalidated: amount changed from 200,000,000 to '
            '400,000,000. Re-submitted for approval.',
            self._chatter(order))

    # -- 2. same band is still a different amount -----------------------

    def test_same_band_amount_change_still_invalidates_and_b_reapproves(self):
        order = self._quotation(200 * self.M, self.user_c)
        self._attach(order, 'PO_same_band.txt')
        order.with_user(self.user_c).action_confirm()
        self._approve(order, self.user_b)
        old_request = self._request_for(order)

        order.order_line[:1].write({'price_unit': 250 * self.M})
        order.invalidate_recordset()
        self.assertAlmostEqual(order.amount_total, 250 * self.M, places=2)

        self.assertIs(order.with_user(self.user_c).action_confirm(), True)
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        old_request.invalidate_recordset()
        self.assertEqual(old_request.state, 'cancelled')

        new_request = self._request_for(order)
        self.assertAlmostEqual(new_request.amount, 250 * self.M, places=2)
        # The band and the approver set are identical, but the approver
        # approved 200M, not a band, so B has to approve again.
        self.assertEqual(
            new_request.eligible_group_ids,
            self.category_a | self.category_b)
        self._approve(order, self.user_b)

        self._attach(order, 'PO_same_band_2.txt')
        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')

    # -- 3. unchanged amount is a regression guard ----------------------

    def test_unchanged_amount_converts_without_a_new_request(self):
        order = self._quotation(200 * self.M, self.user_c)
        self._attach(order)
        order.with_user(self.user_c).action_confirm()
        self._approve(order, self.user_b)
        request = self._request_for(order)

        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()

        self.assertEqual(order.state, 'sale')
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(len(self._requests(order)), 1)
        self.assertEqual(self._request_for(order), request)
        self.assertNotIn('Approval invalidated', self._chatter(order))

    # -- 4. direct pass is not invalidated ------------------------------

    def test_direct_pass_unchanged_still_converts(self):
        order = self._quotation(200 * self.M, self.user_b)
        self._attach(order, 'PO_direct.txt')

        self.assertNotIsInstance(
            order.with_user(self.user_b).action_confirm(), dict)
        order.invalidate_recordset()

        self.assertEqual(order.state, 'sale')
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(len(self._requests(order)), 1)
        self.assertEqual(self._request_for(order).state, 'approved')
        self.assertNotIn('Approval invalidated', self._chatter(order))

    # -- 5. purchase order crosses the project band ---------------------

    def test_project_po_amount_change_blocks_and_requires_a(self):
        order = self._create_purchase_order(
            amount=49 * self.M, creator=self.user_b, project=self.project,
            no_tax=True)
        order.with_user(self.user_b).action_submit_for_review()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        old_request = self._request_for(order)
        self.assertEqual(old_request.document_class, 'purchase_project')

        order.order_line[:1].write({'price_unit': 60 * self.M})
        order.invalidate_recordset()
        self.assertAlmostEqual(order.amount_total, 60 * self.M, places=2)

        self.assertIs(order.with_user(self.user_b).button_confirm(), True)
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertNotEqual(order.state, 'purchase')

        old_request.invalidate_recordset()
        self.assertEqual(old_request.state, 'cancelled')
        new_request = self._request_for(order)
        self.assertAlmostEqual(new_request.amount, 60 * self.M, places=2)
        self.assertEqual(new_request.eligible_group_ids, self.category_a)

    # -- 6. customer invoice -------------------------------------------

    def test_invoice_amount_change_blocks_and_resubmits(self):
        move = self._create_invoice(
            amount=200 * self.M, creator=self.user_c, no_tax=True)
        self.assertIs(move.with_user(self.user_c).action_post(), True)
        self._approve(move, self.user_b)
        old_request = self._request_for(move)

        move.invoice_line_ids[:1].write({'price_unit': 400 * self.M})
        move.invalidate_recordset()
        self.assertAlmostEqual(move.amount_total, 400 * self.M, places=2)

        self.assertIs(move.with_user(self.user_c).action_post(), True)
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'pending_approval')
        self.assertEqual(move.state, 'draft')

        old_request.invalidate_recordset()
        self.assertEqual(old_request.state, 'cancelled')
        new_request = self._request_for(move)
        self.assertAlmostEqual(new_request.amount, 400 * self.M, places=2)
        self.assertEqual(new_request.eligible_group_ids,
                         self.category_a | self.category_b)

    # -- 7. document class change --------------------------------------

    def test_overhead_po_link_to_project_invalidates_by_class(self):
        order = self._create_purchase_order(
            amount=100 * self.M, creator=self.user_b, no_tax=True)
        order.with_user(self.user_b).action_submit_for_review()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        old_request = self._request_for(order)
        self.assertEqual(old_request.document_class, 'purchase_overhead')

        order.write({'project_id': self.project.id})
        order.invalidate_recordset()
        self.assertEqual(
            order._get_approval_document_class(), 'purchase_project')

        self.assertIs(order.with_user(self.user_b).button_confirm(), True)
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')

        old_request.invalidate_recordset()
        self.assertEqual(old_request.state, 'cancelled')
        new_request = self._request_for(order)
        self.assertEqual(new_request.document_class, 'purchase_project')
        self.assertEqual(new_request.eligible_group_ids, self.category_a)
        # The amount did not change, so no amount chatter is posted.
        self.assertNotIn('Approval invalidated', self._chatter(order))

    # -- 8. rounding tolerance -----------------------------------------

    def test_one_thousandth_difference_does_not_invalidate(self):
        order = self._quotation(200 * self.M, self.user_c)
        order.with_user(self.user_c).action_submit_for_review()
        self._approve(order, self.user_b)

        with patch.object(
                type(order), '_get_approval_amount',
                lambda self: 200000000.001):
            self.assertTrue(order._approval_is_still_current())
        with patch.object(
                type(order), '_get_approval_amount',
                lambda self: 200000000.01):
            self.assertFalse(order._approval_is_still_current())

    # -- 9. idempotency -------------------------------------------------

    def test_second_confirm_while_pending_does_not_cancel_twice(self):
        order = self._quotation(200 * self.M, self.user_c)
        self._attach(order)
        order.with_user(self.user_c).action_confirm()
        self._approve(order, self.user_b)

        order.order_line[:1].write({'price_unit': 400 * self.M})
        order.invalidate_recordset()
        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertEqual(len(self._requests(order)), 2)
        self.assertEqual(len(self._requests(order).filtered(
            lambda request: request.state == 'cancelled')), 1)

        with self.assertRaisesRegex(UserError, "requires approval"):
            order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(len(self._requests(order)), 2)
        self.assertEqual(len(self._requests(order).filtered(
            lambda request: request.state == 'cancelled')), 1)

    # -- 10. zero-amount delivery and unchanged payment -----------------

    def test_delivery_with_unchanged_zero_amount_never_invalidates(self):
        picking = self._create_delivery()
        self.assertIs(picking.with_user(self.user_c).button_validate(), True)
        picking.invalidate_recordset()
        self.assertEqual(picking.approval_state, 'pending_approval')
        old_request = self._request_for(picking)
        self.assertAlmostEqual(old_request.amount, 0.0, places=2)
        self._approve(picking, self.user_b)

        picking.with_user(self.user_c).button_validate()
        picking.invalidate_recordset()

        self.assertEqual(picking.state, 'done')
        self.assertEqual(picking.approval_state, 'approved')
        self.assertEqual(self._request_for(picking), old_request)
        self.assertNotIn('Approval invalidated', self._chatter(picking))

    def test_payment_with_unchanged_amount_never_invalidates(self):
        payment = self._create_payment(100 * self.M)
        self.assertIs(payment.with_user(self.user_c).action_post(), True)
        payment.invalidate_recordset()
        self.assertEqual(payment.approval_state, 'pending_approval')
        old_request = self._request_for(payment)
        self._approve(payment, self.user_b)

        payment.with_user(self.user_c).action_post()
        payment.invalidate_recordset()

        self.assertEqual(payment.state, 'in_process')
        self.assertEqual(payment.approval_state, 'approved')
        self.assertEqual(self._request_for(payment), old_request)
        self.assertNotIn('Approval invalidated', self._chatter(payment))

    # -- 11. foreign currency ------------------------------------------

    def test_usd_rate_move_invalidates_and_states_the_amounts(self):
        rate = self._rate(16000.0)
        order = self._create_sale_order(
            amount=10000.0, currency=self.usd, date_order='2026-06-01',
            creator=self.user_c, no_tax=True)
        self._attach(order, 'PO_usd.txt')
        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        old_request = self._request_for(order)
        self.assertAlmostEqual(old_request.amount, 160 * self.M, places=2)
        self._approve(order, self.user_b)

        rate.write({'rate': 1.0 / 17000.0})
        order.invalidate_recordset()
        self.assertAlmostEqual(order._get_approval_amount(), 170 * self.M,
                               places=2)

        self.assertIs(order.with_user(self.user_c).action_confirm(), True)
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        old_request.invalidate_recordset()
        self.assertEqual(old_request.state, 'cancelled')
        new_request = self._request_for(order)
        self.assertAlmostEqual(new_request.amount, 170 * self.M, places=2)
        self.assertIn(
            'Approval invalidated: amount changed from 160,000,000 to '
            '170,000,000. Re-submitted for approval.',
            self._chatter(order))

    def test_usd_without_any_rate_still_fails_closed(self):
        order = self._create_sale_order(
            amount=10000.0, currency=self.usd, date_order='2026-06-01',
            creator=self.user_c, no_tax=True)
        with self.assertRaisesRegex(
                UserError, "No currency rate is configured for USD"):
            order.with_user(self.user_c).action_confirm()
        self.assertFalse(self._request_for(order))

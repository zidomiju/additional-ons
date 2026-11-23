from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.custom_approval_matrix.tests.common import ApprovalTestCommon


@tagged('post_install', '-at_install')
class TestApprovalIntegration(ApprovalTestCommon):
    """Sale, Purchase and Accounting gates."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sale_rule = cls._create_rule(
            'sale.order', 0.0, 0.0, a='approve', c='review', mode='sequential')
        cls.purchase_rule = cls._create_rule(
            'purchase.order', 0.0, 0.0, a='approve', c='review',
            mode='sequential')
        cls.account_rule = cls._create_rule(
            'account.move', 0.0, 0.0, a='approve', c='review',
            can_create=False, mode='sequential')
        cls.finance_user = new_test_user(
            cls.env,
            login='p7_integration_finance',
            name='P7 Integration Finance',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_c,'
                'account.group_account_invoice'
            ),
            initials='PI',
            lang='en_US',
        )
        cls.purchase_user = new_test_user(
            cls.env,
            login='p7_integration_purchase',
            name='P7 Integration Purchase',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_c,'
                'purchase.group_purchase_user'
            ),
            initials='PQ',
            lang='en_US',
        )
        cls._create_account_fixtures()

    @staticmethod
    def _assert_reload(test_case, result):
        """A pending submit returns True so the client reloads the form."""
        test_case.assertIs(result, True)

    def test_sale_confirm_in_draft_submits_and_reloads(self):
        order = self._create_sale_order()
        result = order.with_user(self.user_c).action_confirm()

        self._assert_reload(self, result)
        self.assertEqual(order.approval_state, 'pending_review')
        self.assertTrue(self._request_for(order))

    def test_sale_confirm_while_pending_raises(self):
        order = self._create_sale_order()
        order.with_user(self.user_c).action_confirm()

        with self.assertRaisesRegex(UserError, "requires approval"):
            order.with_user(self.user_c).action_confirm()

    def test_sale_confirm_when_approved_runs_super(self):
        order = self._create_sale_order()
        self.env['ir.attachment'].sudo().create({
            'name': 'PO_phase7.txt',
            'res_model': 'sale.order',
            'res_id': order.id,
            'datas': 'UGhhc2UgNw==',
        })
        order.sudo().write({'approval_state': 'approved'})

        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')

    def test_purchase_confirm_in_draft_submits_and_reloads(self):
        order = self._create_purchase_order()
        result = order.with_user(self.purchase_user).button_confirm()

        self._assert_reload(self, result)
        self.assertEqual(order.approval_state, 'pending_review')
        self.assertTrue(self._request_for(order))

    def test_purchase_confirm_while_pending_raises(self):
        order = self._create_purchase_order()
        order.with_user(self.purchase_user).button_confirm()

        with self.assertRaisesRegex(UserError, "requires approval"):
            order.with_user(self.purchase_user).button_confirm()

    def test_purchase_confirm_when_approved_runs_super(self):
        order = self._create_purchase_order()
        order.sudo().write({'approval_state': 'approved'})

        order.with_user(self.purchase_user).button_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'purchase')

    def test_account_post_in_draft_submits_and_reloads(self):
        move = self._create_move()
        result = move.with_user(self.finance_user).action_post()

        self._assert_reload(self, result)
        self.assertEqual(move.approval_state, 'pending_review')
        self.assertTrue(self._request_for(move))

    def test_account_post_while_pending_raises(self):
        move = self._create_move()
        move.with_user(self.finance_user).action_post()

        with self.assertRaisesRegex(UserError, "requires approval"):
            move.with_user(self.finance_user).action_post()

    def test_account_post_when_approved_runs_super(self):
        move = self._create_move()
        move.sudo().write({'approval_state': 'approved'})

        move.with_user(self.finance_user).action_post()
        move.invalidate_recordset()
        self.assertEqual(move.state, 'posted')

    def test_sale_confirm_any_one_single_approval_closes(self):
        # Default mode: one approval from either eligible category is enough,
        # and the creator may then confirm the order.
        self.env['custom.approval.matrix.rule'].sudo().search([
            ('model_name', '=', 'sale.order'),
        ]).unlink()
        self._create_rule('sale.order', 0.0, 0.0, a='approve', b='approve')

        order = self._create_sale_order()
        result = order.with_user(self.user_c).action_confirm()
        self._assert_reload(self, result)
        self.assertEqual(order.approval_state, 'pending_approval')

        request = self._request_for(order)
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)
        self.assertFalse(request.current_approver_group_id)

        self.env['ir.attachment'].sudo().create({
            'name': 'PO_any_one.txt',
            'res_model': 'sale.order',
            'res_id': order.id,
            'datas': 'QU0tMQ==',
        })
        order.with_user(self.user_b).action_approve()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')

        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')

    def test_account_create_gate_ignores_user_context(self):
        Move = self.env['account.move'].with_user(self.finance_user)
        with self.assertRaisesRegex(
                UserError, "not allowed to create Finance records"):
            Move.with_context(skip_approval_matrix=True).create(
                self._move_vals())

        move = self.env['account.move'].sudo().create(self._move_vals())
        self.assertTrue(move.exists())

    def test_cancel_cleanup_sale(self):
        order = self._create_sale_order()
        self._submit(order)
        order.sudo().action_cancel()

        self._assert_cancel_cleanup(order)

    def test_cancel_cleanup_purchase(self):
        order = self._create_purchase_order()
        self._submit(order)
        order.sudo().button_cancel()

        self._assert_cancel_cleanup(order)

    def test_cancel_cleanup_account(self):
        move = self._create_move()
        self._submit(move)
        move.sudo().button_cancel()

        self._assert_cancel_cleanup(move)

    def _assert_cancel_cleanup(self, document):
        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'draft')
        self.assertFalse(document.current_approver_group_id)
        self.assertEqual(request.state, 'rejected')
        self.assertFalse(request.current_approver_group_id)
        self.assertFalse(document.sudo().activity_ids)
        cancelled = request.log_ids.filtered(
            lambda log: log.action == 'rejected' and
            log.notes == 'Document cancelled.')
        self.assertTrue(cancelled)


@tagged('post_install', '-at_install')
class TestReloadAndReset(ApprovalTestCommon):
    """Developer smoke-test fixes: reload on submit, reset on cancel/draft.

    * A pending submit returns ``True`` so the client reloads the form and the
      approval statusbar updates (it used to return a client notification,
      which left the statusbar stale).
    * Cancelling an *approved* document resets ``approval_state`` to draft, and
      so does Reset to Draft, so the document cannot come back pre-approved.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._create_rule('sale.order', 0.0, 0.0, a='approve', b='approve')
        cls._create_rule('purchase.order', 0.0, 0.0, a='approve', b='approve')
        cls._create_rule('account.move', 0.0, 0.0, a='approve', b='approve')
        cls.purchase_user = new_test_user(
            cls.env,
            login='p7_reset_purchase',
            name='P7 Reset Purchase',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_c,'
                'purchase.group_purchase_user'
            ),
            initials='PR',
            lang='en_US',
        )
        cls.finance_user = new_test_user(
            cls.env,
            login='p7_reset_finance',
            name='P7 Reset Finance',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_c,'
                'account.group_account_invoice,'
                # Resetting a validated (posted) entry to draft is an
                # accountant action in core Odoo 19; the approval reset under
                # test only has to follow a legal reset.
                'account.group_account_user'
            ),
            initials='PF',
            lang='en_US',
        )
        cls._create_account_fixtures()

    # -- A: the form reloads after a pending submit ----------------------

    def test_pending_submit_returns_reload(self):
        order = self._create_sale_order(creator=self.user_c)

        result = order.with_user(self.user_c).action_confirm()

        self.assertIs(result, True)
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertTrue(self._request_for(order))

    def test_pending_submit_returns_reload_for_every_gated_action(self):
        po = self._create_purchase_order(
            creator=self.purchase_user, no_tax=True)
        self.assertIs(po.with_user(self.purchase_user).button_confirm(), True)
        self.assertEqual(po.approval_state, 'pending_approval')

        move = self._create_move(creator=self.finance_user)
        self.assertIs(move.with_user(self.finance_user).action_post(), True)
        self.assertEqual(move.approval_state, 'pending_approval')

    # -- B: cancel resets an approved document ---------------------------

    def test_cancel_resets_approved_po(self):
        order = self._create_purchase_order(
            creator=self.purchase_user, no_tax=True)
        order.with_user(self.purchase_user).button_confirm()
        self.assertEqual(order.approval_state, 'pending_approval')

        self.assertTrue(order.with_user(self.user_b).action_approve())
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')

        order.with_user(self.purchase_user).button_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'purchase')

        order.with_user(self.purchase_user).button_cancel()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'cancel')
        self.assertEqual(order.approval_state, 'draft')

    def test_cancel_resets_approved_sale_and_entry(self):
        order = self._create_sale_order(creator=self.user_c)
        self.env['ir.attachment'].sudo().create({
            'name': 'PO_reset.txt',
            'res_model': 'sale.order',
            'res_id': order.id,
            'datas': 'UkVTRVQ=',
        })
        order.with_user(self.user_c).action_confirm()
        self.assertTrue(order.with_user(self.user_a).action_approve())
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')

        order.with_user(self.user_c).action_cancel()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'draft')

        move = self._create_move(creator=self.finance_user)
        move.with_user(self.finance_user).action_post()
        self.assertTrue(move.with_user(self.user_b).action_approve())
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'approved')
        move.with_user(self.finance_user).action_post()
        move.invalidate_recordset()
        self.assertEqual(move.state, 'posted')

        move.with_user(self.finance_user).button_cancel()
        move.invalidate_recordset()
        self.assertEqual(move.state, 'cancel')
        self.assertEqual(move.approval_state, 'draft')

    # -- C: reset to draft keeps the reset and re-submits fresh ----------

    def test_draft_resets_approval_and_reconfirm_resubmits_po(self):
        order = self._create_purchase_order(
            creator=self.purchase_user, no_tax=True)
        order.with_user(self.purchase_user).button_confirm()
        self.assertTrue(order.with_user(self.user_b).action_approve())
        order.with_user(self.purchase_user).button_confirm()
        order.with_user(self.purchase_user).button_cancel()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'draft')
        previous_request = self._request_for(order)

        order.with_user(self.purchase_user).button_draft()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'draft')
        self.assertEqual(order.approval_state, 'draft')
        self.assertEqual(self._request_for(order), previous_request)

        order.with_user(self.purchase_user).button_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        fresh_request = self._request_for(order)
        self.assertNotEqual(fresh_request, previous_request)
        self.assertIn(fresh_request.state, ('pending_review', 'pending_approval'))

    def test_draft_resets_approval_and_reconfirm_resubmits_sale_and_entry(self):
        order = self._create_sale_order(creator=self.user_c)
        self.env['ir.attachment'].sudo().create({
            'name': 'PO_reset2.txt',
            'res_model': 'sale.order',
            'res_id': order.id,
            'datas': 'UkVTRVQy',
        })
        order.with_user(self.user_c).action_confirm()
        self.assertTrue(order.with_user(self.user_a).action_approve())
        order.with_user(self.user_c).action_confirm()
        order.with_user(self.user_c).action_cancel()
        order.invalidate_recordset()
        order.with_user(self.user_c).action_draft()
        order.invalidate_recordset()
        self.assertEqual(order.state, 'draft')
        self.assertEqual(order.approval_state, 'draft')

        order.with_user(self.user_c).action_confirm()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')

        move = self._create_move(creator=self.finance_user)
        move.with_user(self.finance_user).action_post()
        self.assertTrue(move.with_user(self.user_b).action_approve())
        move.with_user(self.finance_user).action_post()
        move.with_user(self.finance_user).button_draft()
        move.invalidate_recordset()
        self.assertEqual(move.state, 'draft')
        self.assertEqual(move.approval_state, 'draft')

        move.with_user(self.finance_user).action_post()
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'pending_approval')


@tagged('post_install', '-at_install')
class TestDocumentClassRouting(ApprovalTestCommon):
    """AM-2: the client matrix expressed through class + creator + action.

    The scenarios follow the transcribed 20-row matrix: a required category
    (``approve``) must act, an ``escalation`` category may act, and a rule with
    no required category is a direct pass. The creator's own category is always
    removed (segregation of duties).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._create_account_fixtures()

    def setUp(self):
        super().setUp()
        self.env['custom.approval.matrix.rule'].sudo().search([]).unlink()

    # -- quotations ------------------------------------------------------

    def test_creator_c_quotation_under_300m_needs_b_and_a_may_help(self):
        self._create_rule(
            'sale.order', 0.0, 300000000.0, a='escalation', b='approve',
            document_class='quotation', creator_category='c')
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_c, no_tax=True)
        self.assertEqual(order._get_approval_document_class(), 'quotation')

        order.with_user(self.user_c).action_submit_for_review()
        request = self._request_for(order)
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertEqual(request.creator_category, 'c')
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)

        self.assertTrue(order.with_user(self.user_a).action_approve())
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')

    def test_creator_c_quotation_under_300m_also_closes_on_b(self):
        self._create_rule(
            'sale.order', 0.0, 300000000.0, a='escalation', b='approve',
            document_class='quotation', creator_category='c')
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_c)
        order.with_user(self.user_c).action_submit_for_review()

        self.assertTrue(order.with_user(self.user_b).action_approve())
        order.invalidate_recordset()
        request = self._request_for(order)
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(request.approved_by_group_id, self.category_b)

    def test_creator_b_quotation_under_300m_direct_passes_in_one_click(self):
        # Aturan 2: B creates <= 300M -> no A approval. A stays escalation.
        self._create_rule(
            'sale.order', 0.0, 300000000.0, a='escalation', b='none',
            document_class='quotation', creator_category='b')
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_b, user=self.user_b,
            no_tax=True)
        self.env['ir.attachment'].sudo().create({
            'name': 'PO_am2.txt',
            'res_model': 'sale.order',
            'res_id': order.id,
            'datas': 'QU0y',
        })

        result = order.with_user(self.user_b).action_confirm()

        order.invalidate_recordset()
        request = self._request_for(order)
        # No notification dict was returned: the confirmation ran through.
        self.assertNotIsInstance(result, dict)
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(order.state, 'sale')
        self.assertEqual(request.state, 'approved')
        self.assertFalse(request.eligible_group_ids - self.category_a)

    def test_creator_b_quotation_over_300m_requires_a_and_excludes_b(self):
        # Aturan 3: B creates > 300M -> A mandatory, B may not approve.
        self._create_rule(
            'sale.order', 300000001.0, 0.0, a='approve', b='none',
            document_class='quotation', creator_category='b')
        order = self._create_sale_order(
            amount=400000000.0, creator=self.user_b, no_tax=True)
        order.with_user(self.user_b).action_submit_for_review()

        request = self._request_for(order)
        self.assertEqual(request.eligible_group_ids, self.category_a)
        self.assertNotIn(self.category_b, request.eligible_group_ids)

        with self.assertRaisesRegex(UserError, "not allowed to approve"):
            order.with_user(self.user_b).action_approve()

        self.assertTrue(order.with_user(self.user_a).action_approve())
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')

    def test_creator_c_cannot_create_a_quotation_over_300m(self):
        # Row 4 of the matrix: C may not create a quotation above 300M.
        self._create_rule(
            'sale.order', 0.0, 300000000.0, c='approve', can_create=True,
            document_class='quotation', creator_category='c')
        self._create_rule(
            'sale.order', 300000001.0, 0.0, a='approve',
            document_class='quotation', creator_category='c')
        order = self._create_sale_order(amount=400000000.0)

        self.assertFalse(order.with_user(self.user_c).check_user_can_create(
            'sale.order', 400000000.0, 'quotation'))
        self.assertTrue(order.with_user(self.user_c).check_user_can_create(
            'sale.order', 200000000.0, 'quotation'))

    # -- purchase orders -------------------------------------------------

    def test_creator_c_overhead_po_needs_b(self):
        self._create_rule(
            'purchase.order', 0.0, 0.0, a='escalation', b='approve',
            document_class='purchase_overhead', creator_category='c')
        order = self._create_purchase_order(creator=self.user_c, no_tax=True)
        self.assertEqual(
            order._get_approval_document_class(), 'purchase_overhead')

        order.with_user(self.user_c).action_submit_for_review()
        request = self._request_for(order)
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)
        self.assertTrue(order.with_user(self.user_b).action_approve())

    def test_creator_b_overhead_po_direct_passes(self):
        self._create_rule(
            'purchase.order', 0.0, 0.0, a='escalation',
            document_class='purchase_overhead', creator_category='b')
        order = self._create_purchase_order(creator=self.user_b, no_tax=True)

        order.with_user(self.user_b).action_submit_for_review()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(self._request_for(order).state, 'approved')

    def test_creator_c_project_po_under_50m_needs_b(self):
        project = self.env['project.project'].sudo().create({
            'name': 'AM-2 Project',
        })
        self._create_rule(
            'purchase.order', 0.0, 50000000.0, a='escalation', b='approve',
            document_class='purchase_project', creator_category='c')
        order = self._create_purchase_order(
            amount=40000000.0, creator=self.user_c, project=project)
        self.assertEqual(
            order._get_approval_document_class(), 'purchase_project')

        order.with_user(self.user_c).action_submit_for_review()
        request = self._request_for(order)
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)
        self.assertTrue(order.with_user(self.user_b).action_approve())

    def test_creator_a_project_po_over_50m_direct_passes_by_sod(self):
        # A is the creator, so A is removed from the required set; nothing
        # else is required and the document direct-passes.
        project = self.env['project.project'].sudo().create({
            'name': 'AM-2 Project A',
        })
        self._create_rule(
            'purchase.order', 300000001.0, 0.0, a='approve',
            document_class='purchase_project', creator_category='a')
        order = self._create_purchase_order(
            amount=400000000.0, creator=self.user_a, project=project)

        order.with_user(self.user_a).action_submit_for_review()
        order.invalidate_recordset()
        request = self._request_for(order)
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(request.creator_category, 'a')
        self.assertFalse(request.approved_by_group_id)
        self.assertIn(
            'Submitted and approved; no approver is required for this document.',
            request.log_ids.mapped('notes'))

    # -- invoices --------------------------------------------------------

    def test_creator_c_invoice_needs_b(self):
        self._create_rule(
            'account.move', 0.0, 0.0, a='escalation', b='approve',
            document_class='invoice', creator_category='c')
        move = self._create_invoice(creator=self.user_c)
        self.assertEqual(move._get_approval_document_class(), 'invoice')

        move.with_user(self.user_c).action_submit_for_review()
        request = self._request_for(move)
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)
        self.assertTrue(move.with_user(self.user_b).action_approve())

    def test_creator_b_invoice_direct_passes_and_a_may_still_veto(self):
        self._create_rule(
            'account.move', 0.0, 0.0, a='escalation',
            document_class='invoice', creator_category='b')
        move = self._create_invoice(creator=self.user_b)

        move.with_user(self.user_b).action_submit_for_review()
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'approved')
        self.assertEqual(move.state, 'draft')

        # Q8: the escalation category may still reject after the fact, and the
        # invoice's own state never moves. With a single eligible category its
        # veto ends the round, so the approval falls back to draft.
        move.sudo().write({'rejection_reason': 'BOD disagrees'})
        self.assertTrue(move.with_user(self.user_a).action_reject())
        move.invalidate_recordset()
        self.assertEqual(move.state, 'draft')
        self.assertEqual(move.approval_state, 'draft')
        self.assertEqual(self._request_for(move).state, 'rejected')

    def test_direct_pass_with_two_escalation_categories_stays_pending(self):
        self._create_rule(
            'account.move', 0.0, 0.0, a='escalation', b='escalation',
            document_class='invoice', creator_category='c')
        move = self._create_invoice(creator=self.user_c)

        move.with_user(self.user_c).action_submit_for_review()
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'approved')

        move.sudo().write({'rejection_reason': 'veto'})
        self.assertTrue(move.with_user(self.user_a).action_reject())
        move.invalidate_recordset()
        # B has not vetoed, so the document stays open for it.
        self.assertEqual(move.approval_state, 'pending_approval')
        self.assertEqual(move.state, 'draft')
        self.assertTrue(move.with_user(self.user_b).action_approve())

    def test_journal_entry_uses_its_own_class(self):
        self._create_rule(
            'account.move', 0.0, 0.0, b='approve',
            document_class='journal_entry', creator_category='c')
        self._create_rule(
            'account.move', 0.0, 0.0, a='approve',
            document_class='invoice', creator_category='c')
        move = self._create_move(creator=self.user_c)
        self.assertEqual(
            move._get_approval_document_class(), 'journal_entry')


@tagged('post_install', '-at_install')
class TestSeededMatrixRules(ApprovalTestCommon):
    """AM-4: the seeded client rules are the subject, not hand-built rules.

    Every rule is read back through its xmlid, so this class fails if the seed
    data is missing, renamed or altered. Rules are NOT unlinked here; the
    seeded set and any human rule on the database coexist, and specificity
    decides between them.
    """

    _unlink_rules = False

    REF = 'lika_approval_integration.rule_'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._create_account_fixtures()
        # The a-created quotation direct-pass scenario below confirms the order
        # to 'sale' as user_a, so user_a needs the sales ACL it would hold in
        # production; the shared fixture carries only its approval group.
        cls.user_a.sudo().write({'group_ids': [
            (4, cls.env.ref('sales_team.group_sale_salesman').id),
        ]})
        cls.seeded = cls.env['custom.approval.matrix.rule']
        for xmlid in (
                'quotation_created_by_c', 'quotation_created_by_b',
                'quotation_created_by_a', 'quotation_created_by_d',
                'quotation_over_300m',
                'po_overhead_created_by_c', 'po_overhead_created_by_b',
                'po_overhead_created_by_a',
                'po_project_under_50m_created_by_c',
                'po_project_under_50m_created_by_d',
                'po_project_under_50m_created_by_b',
                'po_project_under_50m_created_by_a',
                'po_project_over_50m',
                'invoice_created_by_c', 'invoice_created_by_b',
                'vendor_bill_created_by_c', 'vendor_bill_created_by_b',
                'journal_entry_created_by_c',
                'journal_entry_created_by_b',
                'delivery_created_by_c', 'delivery_created_by_d',
                'delivery_created_by_b', 'delivery_created_by_a',
                'payment_created_by_c', 'payment_created_by_b',
                'account_create_right', 'journal_create_right'):
            cls.seeded |= cls.env.ref(cls.REF + xmlid)

    def _rule_for(self, document, document_class, creator):
        return document._get_approval_rule(
            document._name, document._get_approval_amount(),
            document_class, creator)

    # -- the seed itself -------------------------------------------------

    def test_the_seed_now_holds_twenty_seven_rules_on_seven_models(self):
        self.assertEqual(len(self.seeded), 27)
        self.assertEqual(set(self.seeded.mapped('model_name')),
                         {'sale.order', 'purchase.order', 'account.move',
                          'stock.picking', 'account.payment',
                          'account.account', 'account.journal'})

    def test_the_seed_creates_nothing_for_unhooked_models(self):
        seeded_models = set(self.seeded.mapped('model_name'))
        for model in ('crm.lead', 'res.partner', 'product.product',
                      'product.template'):
            self.assertNotIn(model, seeded_models)
        # And no seeded rule is attached to the engine's own document model.
        self.assertNotIn('custom.approval.document', seeded_models)

    def test_seeded_rules_are_idr_and_company_agnostic(self):
        idr = self.env.ref('base.IDR')
        for rule in self.seeded:
            self.assertEqual(rule.currency_id, idr)
            self.assertFalse(rule.company_id)
            self.assertEqual(rule.approval_mode, 'any_one')
            self.assertEqual(rule.category_c_action, 'none')

    # -- quotations ------------------------------------------------------

    def test_quotation_200m_created_by_c_needs_b_and_a_is_escalation(self):
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_c)
        rule = self._rule_for(order, 'quotation', 'c')
        self.assertEqual(rule, self.env.ref(
            self.REF + 'quotation_created_by_c'))

        required, escalation = order._get_rule_action_groups(rule, 'c')
        self.assertEqual(required, self.category_b)
        self.assertEqual(escalation, self.category_a)

        order.with_user(self.user_c).action_submit_for_review()
        request = self._request_for(order)
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertNotEqual(order.approval_state, 'approved')
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)
        self.assertTrue(order.with_user(self.user_a).action_approve())

    def test_quotation_200m_created_by_b_direct_passes(self):
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_b, user=self.user_b)
        self.assertFalse(
            self.env['ir.attachment'].sudo().search_count([
                ('res_model', '=', 'sale.order'), ('res_id', '=', order.id)]))
        self.env['ir.attachment'].sudo().create({
            'name': 'PO_am4.txt',
            'res_model': 'sale.order',
            'res_id': order.id,
            'datas': 'QU00',
        })

        result = order.with_user(self.user_b).action_confirm()

        order.invalidate_recordset()
        request = self._request_for(order)
        self.assertNotIsInstance(result, dict)
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(order.state, 'sale')
        self.assertEqual(request.state, 'approved')
        # Row 3, creator B: A's cell is "No (B)" and Aturan 2 says direct pass,
        # so no category is eligible to act on it at all.
        self.assertFalse(request.eligible_group_ids)
        self.assertFalse(order.with_user(self.user_a).approval_can_reject)

    def test_quotation_under_300m_created_by_a_direct_passes_in_one_click(self):
        # AM-3a fallback rule_quotation_created_by_a: A's escalation is removed
        # by segregation of duties and B is none, so the document approves in
        # one click and the confirmation continues to 'sale'.
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_a, user=self.user_a,
            no_tax=True)
        rule = self._rule_for(order, 'quotation', 'a')
        self.assertEqual(rule, self.env.ref(
            self.REF + 'quotation_created_by_a'))
        self.env['ir.attachment'].sudo().create({
            'name': 'PO_am3a.txt',
            'res_model': 'sale.order',
            'res_id': order.id,
            'datas': 'QU0zYQ==',
        })

        result = order.with_user(self.user_a).action_confirm()

        order.invalidate_recordset()
        request = self._request_for(order)
        self.assertNotIsInstance(result, dict)
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(order.state, 'sale')
        self.assertEqual(request.state, 'approved')
        self.assertIn(
            'Submitted and approved; no approver is required for this document.',
            request.log_ids.mapped('notes'))

    def test_quotation_under_300m_created_by_d_needs_b(self):
        # AM-3a fallback rule_quotation_created_by_d: D creates, B is required
        # and A stays escalation.
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_d, user=self.user_d,
            no_tax=True)
        rule = self._rule_for(order, 'quotation', 'd')
        self.assertEqual(rule, self.env.ref(
            self.REF + 'quotation_created_by_d'))
        required, escalation = order._get_rule_action_groups(rule, 'd')
        self.assertEqual(required, self.category_b)
        self.assertEqual(escalation, self.category_a)

        order.with_user(self.user_d).action_submit_for_review()
        request = self._request_for(order)
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertEqual(request.creator_category, 'd')
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)

    def test_quotation_400m_created_by_b_requires_a(self):
        order = self._create_sale_order(
            amount=400000000.0, creator=self.user_b)
        rule = self._rule_for(order, 'quotation', 'b')
        self.assertEqual(rule, self.env.ref(self.REF + 'quotation_over_300m'))
        required, escalation = order._get_rule_action_groups(rule, 'b')
        self.assertEqual(required, self.category_a)
        self.assertFalse(escalation)

        order.with_user(self.user_b).action_submit_for_review()
        self.assertEqual(self._request_for(order).eligible_group_ids,
                         self.category_a)
        self.assertTrue(order.with_user(self.user_a).action_approve())

    def test_quotation_400m_created_by_a_direct_passes_by_sod(self):
        order = self._create_sale_order(
            amount=400000000.0, creator=self.user_a, no_tax=True)
        rule = self._rule_for(order, 'quotation', 'a')
        self.assertEqual(rule, self.env.ref(self.REF + 'quotation_over_300m'))

        order.with_user(self.user_a).action_submit_for_review()
        order.invalidate_recordset()
        request = self._request_for(order)
        self.assertEqual(order.approval_state, 'approved')
        self.assertFalse(request.approved_by_group_id)
        self.assertIn(
            'Submitted and approved; no approver is required for this document.',
            request.log_ids.mapped('notes'))

    def test_quotation_exactly_300m_uses_the_lower_band(self):
        order = self._create_sale_order(
            amount=300000000.0, creator=self.user_c, no_tax=True)
        rule = self._rule_for(order, 'quotation', 'c')
        self.assertEqual(rule, self.env.ref(
            self.REF + 'quotation_created_by_c'))
        self.assertNotEqual(rule, self.env.ref(self.REF + 'quotation_over_300m'))

    def test_quotation_300000001_uses_the_over_300m_rule(self):
        order = self._create_sale_order(
            amount=300000001.0, creator=self.user_b, no_tax=True)
        rule = self._rule_for(order, 'quotation', 'b')
        self.assertEqual(rule, self.env.ref(self.REF + 'quotation_over_300m'))

    # -- purchase orders -------------------------------------------------

    def test_overhead_po_created_by_c_needs_b(self):
        order = self._create_purchase_order(creator=self.user_c)
        self.assertEqual(
            order._get_approval_document_class(), 'purchase_overhead')
        rule = self._rule_for(order, 'purchase_overhead', 'c')
        self.assertEqual(rule, self.env.ref(
            self.REF + 'po_overhead_created_by_c'))
        required, escalation = order._get_rule_action_groups(rule, 'c')
        self.assertEqual(required, self.category_b)
        self.assertEqual(escalation, self.category_a)

        order.with_user(self.user_c).action_submit_for_review()
        self.assertTrue(order.with_user(self.user_b).action_approve())

    def test_overhead_po_created_by_b_direct_passes(self):
        order = self._create_purchase_order(creator=self.user_b)
        order.with_user(self.user_b).action_submit_for_review()
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(self._request_for(order).eligible_group_ids,
                         self.category_a)

    def test_overhead_po_created_by_a_direct_passes(self):
        # AM-3a fallback rule_po_overhead_created_by_a: A's escalation is
        # removed by segregation of duties and B is none, so the overhead PO
        # approves directly with no approver required.
        order = self._create_purchase_order(creator=self.user_a, no_tax=True)
        rule = self._rule_for(order, 'purchase_overhead', 'a')
        self.assertEqual(rule, self.env.ref(
            self.REF + 'po_overhead_created_by_a'))

        order.with_user(self.user_a).action_submit_for_review()
        order.invalidate_recordset()
        request = self._request_for(order)
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(request.state, 'approved')
        self.assertIn(
            'Submitted and approved; no approver is required for this document.',
            request.log_ids.mapped('notes'))

    def test_project_po_49_999_999_created_by_c_and_d_needs_b(self):
        project = self.env['project.project'].sudo().create({
            'name': 'AM-4 Project',
        })
        for creator, xmlid in (
                (self.user_c, 'po_project_under_50m_created_by_c'),
                (self.user_d, 'po_project_under_50m_created_by_d')):
            order = self._create_purchase_order(
                amount=49999999.0, creator=creator, project=project,
                no_tax=True)
            self.assertEqual(
                order._get_approval_document_class(), 'purchase_project')
            rule = self._rule_for(
                order, 'purchase_project',
                'c' if creator == self.user_c else 'd')
            self.assertEqual(rule, self.env.ref(self.REF + xmlid))
            required, _escalation = order._get_rule_action_groups(
                rule, 'c' if creator == self.user_c else 'd')
            self.assertEqual(required, self.category_b)

    def test_project_po_exactly_50m_uses_the_lower_band(self):
        project = self.env['project.project'].sudo().create({
            'name': 'AM-4 Project 50M',
        })
        order = self._create_purchase_order(
            amount=50000000.0, creator=self.user_c, project=project,
            no_tax=True)
        rule = self._rule_for(order, 'purchase_project', 'c')
        self.assertEqual(rule, self.env.ref(
            self.REF + 'po_project_under_50m_created_by_c'))

    def test_project_po_50000001_created_by_b_requires_a(self):
        project = self.env['project.project'].sudo().create({
            'name': 'AM-4 Project over 50M',
        })
        order = self._create_purchase_order(
            amount=50000001.0, creator=self.user_b, project=project,
            no_tax=True)
        rule = self._rule_for(order, 'purchase_project', 'b')
        self.assertEqual(rule, self.env.ref(self.REF + 'po_project_over_50m'))
        required, _escalation = order._get_rule_action_groups(rule, 'b')
        self.assertEqual(required, self.category_a)

    # -- accounting ------------------------------------------------------

    def test_invoice_vendor_bill_journal_entry_created_by_c_need_b(self):
        cases = (
            ('out_invoice', 'invoice', 'invoice_created_by_c'),
            ('in_invoice', 'vendor_bill', 'vendor_bill_created_by_c'),
            ('entry', 'journal_entry', 'journal_entry_created_by_c'),
        )
        for move_type, klass, xmlid in cases:
            if move_type == 'entry':
                move = self._create_move(creator=self.user_c)
            else:
                move = self._create_invoice(
                    creator=self.user_c, move_type=move_type, no_tax=True)
            self.assertEqual(move._get_approval_document_class(), klass)
            rule = self._rule_for(move, klass, 'c')
            self.assertEqual(rule, self.env.ref(self.REF + xmlid))
            required, escalation = move._get_rule_action_groups(rule, 'c')
            self.assertEqual(required, self.category_b)
            self.assertEqual(escalation, self.category_a)

            move.with_user(self.user_c).action_submit_for_review()
            self.assertEqual(move.approval_state, 'pending_approval')
            self.assertTrue(move.with_user(self.user_b).action_approve())

    def test_invoice_vendor_bill_journal_entry_created_by_b_direct_pass(self):
        cases = (
            ('out_invoice', 'invoice', 'invoice_created_by_b'),
            ('in_invoice', 'vendor_bill', 'vendor_bill_created_by_b'),
            ('entry', 'journal_entry', 'journal_entry_created_by_b'),
        )
        for move_type, klass, xmlid in cases:
            if move_type == 'entry':
                move = self._create_move(creator=self.user_b)
            else:
                move = self._create_invoice(
                    creator=self.user_b, move_type=move_type, no_tax=True)
            rule = self._rule_for(move, klass, 'b')
            self.assertEqual(rule, self.env.ref(self.REF + xmlid))

            move.with_user(self.user_b).action_submit_for_review()
            move.invalidate_recordset()
            self.assertEqual(move.approval_state, 'approved')
            self.assertEqual(move.state, 'draft')
            # A stays escalation, so it may still veto; the journal entry's
            # own state must not move.
            self.assertEqual(
                self._request_for(move).eligible_group_ids, self.category_a)
            move.sudo().write({'rejection_reason': 'BOD disagrees'})
            self.assertTrue(move.with_user(self.user_a).action_reject())
            move.invalidate_recordset()
            self.assertNotEqual(move.approval_state, 'approved')
            self.assertEqual(move.state, 'draft')

    # -- edges -----------------------------------------------------------

    def test_ungrouped_creator_never_matches_a_creator_specific_rule(self):
        order = self._create_sale_order(
            amount=200000000.0, creator=self.user_plain, no_tax=True)
        rule = self._rule_for(order, 'quotation', False)
        self.assertNotEqual(rule, self.env.ref(
            self.REF + 'quotation_created_by_c'))
        self.assertNotEqual(rule, self.env.ref(
            self.REF + 'quotation_created_by_b'))
        # Whatever catch-all this database has, it is never creator-specific.
        if rule:
            self.assertEqual(rule.creator_category, 'any')

    def test_a_class_with_no_rule_still_raises(self):
        document = self._create_document(amount=500.0)
        self.assertEqual(document._get_approval_document_class(), 'any')
        with self.assertRaisesRegex(UserError, "No approval rule is configured"):
            self._submit(document)


@tagged('post_install', '-at_install')
class TestSeededMatrixRowOutcomes(ApprovalTestCommon):
    """AM-5: pin the in-force outcome of every real seeded matrix row.

    The rules are read back through their xmlids and never unlinked, so this is
    a regression test on the shipped data, not on a hand-built fixture. The
    expected ``required`` set is asserted with exact equality; a required
    category that is silently emptied — the fail-open risk recorded in
    ``FOLLOW-UPS.md`` blocker 5 — makes the row fail instead of quietly
    direct-passing the document.
    """

    _unlink_rules = False

    REF = 'lika_approval_integration.rule_'

    def _resolve(self, model, amount, document_class, creator):
        host = self.env['custom.approval.document']
        rule = host._get_approval_rule(
            model, amount, document_class, creator)
        required, escalation = host._get_rule_action_groups(rule, creator)
        return rule, required, escalation

    def test_seeded_matrix_row_outcomes(self):
        M = 1000000.0
        empty = self.env['res.groups']
        rows = (
            # label, model, amount, class, creator, xmlid, required, escalation
            ('quotation <=300M by C', 'sale.order', 200 * M, 'quotation', 'c',
             'quotation_created_by_c', self.category_b, self.category_a),
            ('quotation <=300M by B direct pass', 'sale.order', 200 * M,
             'quotation', 'b', 'quotation_created_by_b', empty, empty),
            ('quotation <=300M by A direct pass', 'sale.order', 200 * M,
             'quotation', 'a', 'quotation_created_by_a', empty, empty),
            ('quotation <=300M by D needs B', 'sale.order', 200 * M,
             'quotation', 'd', 'quotation_created_by_d',
             self.category_b, self.category_a),
            ('quotation >300M by B needs A', 'sale.order', 400 * M,
             'quotation', 'b', 'quotation_over_300m',
             self.category_a, empty),
            ('quotation >300M by A direct passes by SoD', 'sale.order', 400 * M,
             'quotation', 'a', 'quotation_over_300m', empty, empty),
            ('quotation exactly 300M is the lower band', 'sale.order', 300 * M,
             'quotation', 'c', 'quotation_created_by_c',
             self.category_b, self.category_a),
            ('quotation 300,000,001 is the over band', 'sale.order',
             300 * M + 1, 'quotation', 'b', 'quotation_over_300m',
             self.category_a, empty),
            ('overhead PO by C needs B', 'purchase.order', 100 * M,
             'purchase_overhead', 'c', 'po_overhead_created_by_c',
             self.category_b, self.category_a),
            ('overhead PO by B direct pass, A may veto', 'purchase.order',
             100 * M, 'purchase_overhead', 'b', 'po_overhead_created_by_b',
             empty, self.category_a),
            ('overhead PO by A direct pass', 'purchase.order', 100 * M,
             'purchase_overhead', 'a', 'po_overhead_created_by_a',
             empty, empty),
            ('project PO <=50M by C needs B', 'purchase.order', 49 * M,
             'purchase_project', 'c', 'po_project_under_50m_created_by_c',
             self.category_b, self.category_a),
            ('project PO <=50M by D needs B', 'purchase.order', 49 * M,
             'purchase_project', 'd', 'po_project_under_50m_created_by_d',
             self.category_b, self.category_a),
            ('project PO <=50M by B direct pass, A may veto', 'purchase.order',
             49 * M, 'purchase_project', 'b',
             'po_project_under_50m_created_by_b', empty, self.category_a),
            ('project PO <=50M by A direct pass', 'purchase.order', 49 * M,
             'purchase_project', 'a', 'po_project_under_50m_created_by_a',
             empty, empty),
            ('project PO exactly 50M is the lower band', 'purchase.order',
             50 * M, 'purchase_project', 'c',
             'po_project_under_50m_created_by_c',
             self.category_b, self.category_a),
            ('project PO 50,000,001 needs A', 'purchase.order', 50 * M + 1,
             'purchase_project', 'c', 'po_project_over_50m',
             self.category_a, empty),
            ('project PO 50,000,001 by A direct passes by SoD',
             'purchase.order', 50 * M + 1, 'purchase_project', 'a',
             'po_project_over_50m', empty, empty),
            ('invoice by C needs B', 'account.move', 200 * M, 'invoice', 'c',
             'invoice_created_by_c', self.category_b, self.category_a),
            ('invoice by B direct pass, A may veto', 'account.move', 200 * M,
             'invoice', 'b', 'invoice_created_by_b', empty, self.category_a),
            ('vendor bill by C needs B', 'account.move', 200 * M,
             'vendor_bill', 'c', 'vendor_bill_created_by_c',
             self.category_b, self.category_a),
            ('vendor bill by B direct pass, A may veto', 'account.move',
             200 * M, 'vendor_bill', 'b', 'vendor_bill_created_by_b',
             empty, self.category_a),
            ('journal entry by C needs B', 'account.move', 200 * M,
             'journal_entry', 'c', 'journal_entry_created_by_c',
             self.category_b, self.category_a),
            ('journal entry by B direct pass, A may veto', 'account.move',
             200 * M, 'journal_entry', 'b', 'journal_entry_created_by_b',
             empty, self.category_a),
            ('delivery by C needs B', 'stock.picking', 0.0, 'delivery', 'c',
             'delivery_created_by_c', self.category_b, self.category_a),
            ('delivery by D needs B', 'stock.picking', 0.0, 'delivery', 'd',
             'delivery_created_by_d', self.category_b, self.category_a),
            ('delivery by B direct pass, A may veto', 'stock.picking', 0.0,
             'delivery', 'b', 'delivery_created_by_b',
             empty, self.category_a),
            ('delivery by A direct pass', 'stock.picking', 0.0, 'delivery',
             'a', 'delivery_created_by_a', empty, empty),
            ('payment by C needs B', 'account.payment', 100 * M, 'payment', 'c',
             'payment_created_by_c', self.category_b, self.category_a),
            ('payment by B direct pass, A may veto', 'account.payment',
             100 * M, 'payment', 'b', 'payment_created_by_b',
             empty, self.category_a),
        )

        for label, model, amount, klass, creator, xmlid, want_required, \
                want_escalation in rows:
            with self.subTest(row=label):
                rule, required, escalation = self._resolve(
                    model, amount, klass, creator)
                self.assertEqual(
                    rule, self.env.ref(self.REF + xmlid),
                    "%s resolved to %s instead of %s" % (
                        label, rule.name if rule else None, xmlid))
                self.assertEqual(required, want_required, label)
                self.assertEqual(escalation, want_escalation, label)

    def test_seeded_account_and_journal_create_rights(self):
        # Row 17 (chart of accounts) and row 18 (journals): create-right only.
        # B and C may create; A and D are refused, and the refusal must come
        # from the seeded rule rather than from a database ACL.
        for model, klass, xmlid in (
                ('account.account', 'account', 'account_create_right'),
                ('account.journal', 'journal', 'journal_create_right')):
            rule = self.env.ref(self.REF + xmlid)
            self.assertTrue(rule.category_b_can_create)
            self.assertTrue(rule.category_c_can_create)
            self.assertFalse(rule.category_a_can_create)
            self.assertFalse(rule.category_d_can_create)
            for user in (self.user_b, self.user_c):
                self.assertTrue(
                    self.env[model].with_user(user).check_user_can_create(
                        model, document_class=klass),
                    "%s should be allowed to create %s" % (user.name, model))
            for user in (self.user_a, self.user_d):
                self.assertFalse(
                    self.env[model].with_user(user).check_user_can_create(
                        model, document_class=klass),
                    "%s should be refused %s" % (user.name, model))


@tagged('post_install', '-at_install')
class TestCreateGates(ApprovalTestCommon):
    """AM-3a: the sale.order and purchase.order create gates.

    The gate runs inside ``create`` before ``ir.model.access``, so an ungrouped
    user is refused with a ``UserError`` rather than an ``AccessError``. The
    seeded rule set is the subject, so rules are NOT unlinked here.
    """

    _unlink_rules = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The shared category fixtures carry only their approval group; the
        # create-gate tests exercise the gate itself rather than
        # ir.model.access, so grant the domain ACLs those users would hold in
        # production (D creates sales and purchases, System sees everything).
        salesman = cls.env.ref('sales_team.group_sale_salesman')
        purchase_user = cls.env.ref('purchase.group_purchase_user')
        for user in (cls.user_d, cls.user_system):
            user.sudo().write({'group_ids': [
                (4, salesman.id), (4, purchase_user.id),
            ]})

    @classmethod
    def _sale_vals(cls, amount=100.0):
        return {
            'partner_id': cls.partner.id,
            'company_id': cls.company.id,
            'order_line': [(0, 0, {
                'product_id': cls.product.id,
                'product_uom_qty': 1,
                'price_unit': amount,
            })],
        }

    @classmethod
    def _purchase_vals(cls, amount=100.0, project_number=None):
        vals = {
            'partner_id': cls.partner.id,
            'company_id': cls.company.id,
            'order_line': [(0, 0, {
                'product_id': cls.product.id,
                'product_qty': 1,
                'price_unit': amount,
                'name': 'Phase 7 item',
            })],
        }
        if project_number:
            vals['project_number'] = project_number
        return vals

    def test_sale_create_gate_blocks_ungrouped(self):
        with self.assertRaisesRegex(
                UserError, "not allowed to create Sales orders"):
            self.env['sale.order'].with_user(self.user_plain).create(
                self._sale_vals())

    def test_sale_create_gate_allows_b_c_d(self):
        # The amount band is deferred to submit, so the seeded quotation rules
        # (which grant B/C/D create on the lower band) admit all three.
        for user in (self.user_b, self.user_c, self.user_d):
            order = self.env['sale.order'].with_user(user).create(
                self._sale_vals())
            self.assertTrue(order.exists())

    def test_purchase_create_gate_blocks_ungrouped(self):
        with self.assertRaisesRegex(
                UserError, "not allowed to create Purchase orders"):
            self.env['purchase.order'].with_user(self.user_plain).create(
                self._purchase_vals())

    def test_purchase_create_gate_class_aware(self):
        # Sheet row 8 gives D Create=No on overhead, but the project rule grants
        # D create; the class is read from the raw vals before the record exists.
        with self.assertRaisesRegex(
                UserError, "not allowed to create Purchase orders"):
            self.env['purchase.order'].with_user(self.user_d).create(
                self._purchase_vals())

        project = self.env['sale.order'].sudo().create(self._sale_vals())
        order = self.env['purchase.order'].with_user(self.user_d).create(
            self._purchase_vals(project_number=project.id))
        self.assertTrue(order.exists())
        self.assertEqual(order.project_number, project)
        self.assertEqual(order._get_approval_document_class(), 'purchase_project')

    def test_system_and_sudo_bypass_create_gate(self):
        # base.group_system bypasses the category permission checks.
        so = self.env['sale.order'].with_user(self.user_system).create(
            self._sale_vals())
        po = self.env['purchase.order'].with_user(self.user_system).create(
            self._purchase_vals())
        self.assertTrue(so.exists())
        self.assertTrue(po.exists())

        # sudo bypasses the gate entirely (env.su), which is exactly what the
        # purchase_stock reorder flow relies on (stock_rule.py:115).
        so2 = self.env['sale.order'].sudo().create(self._sale_vals())
        po2 = self.env['purchase.order'].sudo().create(self._purchase_vals())
        self.assertTrue(so2.exists())
        self.assertTrue(po2.exists())


@tagged('post_install', '-at_install')
class TestDeliveryGates(ApprovalTestCommon):
    """AM-3c: the stock.picking delivery gate (D17).

    The creator dimension resolves to the validator (the current user), so
    every creator category has a seeded rule. The seeded set is the subject,
    so rules are NOT unlinked here.
    """

    _unlink_rules = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        stock_user = cls.env.ref('stock.group_stock_user')
        for user in (cls.user_a, cls.user_b, cls.user_c, cls.user_d):
            user.sudo().write({'group_ids': [(4, stock_user.id)]})
        cls.warehouse = cls.env.ref('stock.warehouse0')

    def _create_delivery(self, picking_type, qty=1.0):
        """Create a confirmed/assigned picking under sudo (create_uid OdooBot).

        The common product is a consumable, so no stock quant is needed to
        reserve or validate the move (``_should_bypass_reservation``).
        """
        picking = self.env['stock.picking'].sudo().create({
            'picking_type_id': picking_type.id,
            'location_id': picking_type.default_location_src_id.id,
            'location_dest_id': picking_type.default_location_dest_id.id,
            'move_ids': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': qty,
                'product_uom': self.product.uom_id.id,
                'location_id': picking_type.default_location_src_id.id,
                'location_dest_id': picking_type.default_location_dest_id.id,
            })],
        })
        picking.action_confirm()
        picking.action_assign()
        return picking

    def test_delivery_outgoing_c_validates_needs_b(self):
        # D17: the picking was created under sudo (create_uid OdooBot), so the
        # creator category must resolve to the validator (user_c -> C), and B
        # becomes required.
        picking = self._create_delivery(self.warehouse.out_type_id)

        result = picking.with_user(self.user_c).button_validate()

        self.assertIs(result, True)
        picking.invalidate_recordset()
        self.assertEqual(picking.approval_state, 'pending_approval')
        request = self._request_for(picking)
        self.assertEqual(request.creator_category, 'c')
        rule = picking._get_approval_rule(
            picking._name, picking._get_approval_amount(), 'delivery', 'c')
        self.assertEqual(rule, self.env.ref(
            'lika_approval_integration.rule_delivery_created_by_c'))
        required, _escalation = picking._get_rule_action_groups(rule, 'c')
        self.assertEqual(required, self.category_b)
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)

    def test_delivery_internal_transfer_not_gated(self):
        picking = self._create_delivery(self.warehouse.int_type_id)

        picking.with_user(self.user_c).button_validate()

        picking.invalidate_recordset()
        self.assertFalse(self._request_for(picking))
        self.assertEqual(picking.state, 'done')

    def test_delivery_b_validates_direct_pass(self):
        picking = self._create_delivery(self.warehouse.out_type_id)

        result = picking.with_user(self.user_b).button_validate()

        picking.invalidate_recordset()
        self.assertNotIsInstance(result, dict)
        self.assertEqual(picking.approval_state, 'approved')
        self.assertEqual(picking.state, 'done')
        self.assertEqual(self._request_for(picking).state, 'approved')

    def test_delivery_a_validates_direct_pass(self):
        # A's escalation is removed by segregation of duties, so an A-created
        # (A-validated) delivery direct-passes with no approver required.
        picking = self._create_delivery(self.warehouse.out_type_id)

        picking.with_user(self.user_a).button_validate()

        picking.invalidate_recordset()
        self.assertEqual(picking.approval_state, 'approved')
        self.assertEqual(picking.state, 'done')
        self.assertIn(
            'Submitted and approved; no approver is required for this document.',
            self._request_for(picking).log_ids.mapped('notes'))


@tagged('post_install', '-at_install')
class TestPaymentGates(ApprovalTestCommon):
    """AM-3c: the account.payment post gate (D18). No create gate."""

    _unlink_rules = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._create_account_fixtures()
        invoice_group = cls.env.ref('account.group_account_invoice')
        for user in (cls.user_a, cls.user_b, cls.user_c):
            user.sudo().write({'group_ids': [(4, invoice_group.id)]})
        cls.bank_journal = cls.env['account.journal'].sudo().create({
            'name': 'P7 Bank',
            'type': 'bank',
            'code': 'P7B',
            'company_id': cls.company.id,
        })

    def _create_payment(self, user, amount=100.0):
        return self.env['account.payment'].with_user(user).create({
            'amount': amount,
            'payment_type': 'inbound',
            'partner_type': 'customer',
            'partner_id': self.partner.id,
            'journal_id': self.bank_journal.id,
        })

    def test_payment_c_post_needs_b(self):
        payment = self._create_payment(self.user_c)

        result = payment.with_user(self.user_c).action_post()

        self.assertIs(result, True)
        payment.invalidate_recordset()
        self.assertEqual(payment.approval_state, 'pending_approval')
        self.assertEqual(payment.state, 'draft')
        request = self._request_for(payment)
        self.assertEqual(request.creator_category, 'c')
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)

    def test_payment_b_post_direct_pass(self):
        payment = self._create_payment(self.user_b)

        result = payment.with_user(self.user_b).action_post()

        payment.invalidate_recordset()
        self.assertNotIsInstance(result, dict)
        self.assertEqual(payment.approval_state, 'approved')
        self.assertEqual(payment.state, 'in_process')

    def test_payment_no_create_gate(self):
        # D18: no create gate, so user_a can save a draft payment.
        payment = self._create_payment(self.user_a)
        self.assertTrue(payment.exists())
        self.assertEqual(payment.state, 'draft')

        # Posting it raises: no seeded payment rule matches creator A.
        with self.assertRaisesRegex(
                UserError, "No approval rule is configured"):
            payment.with_user(self.user_a).action_post()


@tagged('post_install', '-at_install')
class TestAccountConfigCreateGates(ApprovalTestCommon):
    """AM-3c: account.account / account.journal create-right only (D22)."""

    _unlink_rules = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._create_account_fixtures()
        manager = cls.env.ref('account.group_account_manager')
        for user in (cls.user_a, cls.user_b, cls.user_c, cls.user_d,
                     cls.user_system):
            user.sudo().write({'group_ids': [(4, manager.id)]})

    def _account_vals(self, code):
        return {
            'name': 'P7 Gate Account %s' % code,
            'code': code,
            'account_type': 'asset_current',
            'company_ids': [(6, 0, [self.company.id])],
        }

    def _journal_vals(self, code):
        return {
            'name': 'P7 Gate Journal %s' % code,
            'code': code,
            'type': 'general',
            'company_id': self.company.id,
        }

    def test_account_create_gate_blocks_a_and_d(self):
        for user in (self.user_a, self.user_d):
            with self.assertRaisesRegex(
                    UserError,
                    "not allowed to create this configuration record"):
                self.env['account.account'].with_user(user).create(
                    self._account_vals('BLKACC'))
        for i, user in enumerate((self.user_b, self.user_c)):
            account = self.env['account.account'].with_user(user).create(
                self._account_vals('OKACC%d' % i))
            self.assertTrue(account.exists())

    def test_journal_create_gate_blocks_a_and_d(self):
        # account.journal.code is size=5, so the codes below stay within the
        # column width and remain unique per company.
        for user in (self.user_a, self.user_d):
            with self.assertRaisesRegex(
                    UserError,
                    "not allowed to create this configuration record"):
                self.env['account.journal'].with_user(user).create(
                    self._journal_vals('BLKJR'))
        for code, user in (('OKJA', self.user_b), ('OKJB', self.user_c)):
            journal = self.env['account.journal'].with_user(user).create(
                self._journal_vals(code))
            self.assertTrue(journal.exists())

    def test_account_sudo_create_skips(self):
        # sudo bypasses the gate entirely (chart/company setup and -u load).
        account = self.env['account.account'].sudo().create(
            self._account_vals('SUDOACC'))
        self.assertTrue(account.exists())

        # base.group_system passes check_user_can_create without being sudo.
        account2 = self.env['account.account'].with_user(self.user_system).create(
            self._account_vals('SYSACC'))
        self.assertTrue(account2.exists())

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import ApprovalTestCommon

ENGINE_MODEL = 'custom.approval.document'


@tagged('post_install', '-at_install')
class TestRuleSelection(ApprovalTestCommon):
    """Rule matching, specificity and legacy sequential step construction."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rule_broad = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='review', c='review',
            mode='sequential')
        cls.rule_specific = cls._create_rule(
            ENGINE_MODEL, 100.0, 200.0, a='approve', b='review', c='review',
            mode='sequential')
        cls.company_2 = cls.env['res.company'].sudo().create({
            'name': 'Phase 7 Company 2',
        })
        cls.rule_other_company = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='review', c='review',
            company=cls.company_2, mode='sequential')

    def test_most_specific_rule_is_selected(self):
        document = self._create_document(amount=150.0)
        rule = document._get_approval_rule(ENGINE_MODEL, 150.0)
        self.assertEqual(rule, self.rule_specific)
        self.assertNotEqual(rule, self.rule_broad)

    def test_zero_max_amount_is_unbounded(self):
        document = self._create_document(amount=50.0)
        rule = document._get_approval_rule(ENGINE_MODEL, 5000000.0)
        self.assertEqual(rule, self.rule_broad)

    def test_rules_are_scoped_to_the_user_companies(self):
        document = self._create_document(amount=50.0)
        rules = document.with_user(self.user_c)._get_applicable_rules(
            ENGINE_MODEL, 50.0)
        self.assertIn(self.rule_broad, rules)
        self.assertNotIn(self.rule_other_company, rules)

    def test_no_matching_rule_raises_on_submit(self):
        # No sale.order rule is created in this class.
        order = self._create_sale_order()
        with self.assertRaisesRegex(UserError, "No approval rule is configured"):
            order.with_user(self.user_c).action_submit_for_review()

    def test_steps_follow_sequential_category_order(self):
        document = self._create_document()
        steps = document._get_approval_steps(
            self._create_rule(
                ENGINE_MODEL, 0.0, 0.0, a='approve', b='review', c='review',
                mode='sequential'))
        self.assertEqual([action for action, _group in steps],
                         ['review', 'review', 'approve'])
        self.assertEqual([group for _action, group in steps],
                         [self.category_c, self.category_b, self.category_a])

    def test_both_expands_to_review_then_approve(self):
        document = self._create_document()
        rule = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, c='both', mode='sequential')
        steps = document._get_approval_steps(rule)
        self.assertEqual([action for action, _group in steps],
                         ['review', 'approve'])
        self.assertEqual([group for _action, group in steps],
                         [self.category_c, self.category_c])

    def test_none_steps_are_skipped(self):
        document = self._create_document()
        rule = self._create_rule(ENGINE_MODEL, 0.0, 0.0, mode='sequential')
        self.assertEqual(document._get_approval_steps(rule), [])

    def test_default_approval_mode_is_any_one(self):
        rule = self._create_rule(ENGINE_MODEL, 0.0, 0.0, a='approve')
        self.assertEqual(rule.approval_mode, 'any_one')

    def test_any_one_step_is_a_single_eligible_set(self):
        document = self._create_document()
        rule = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='approve')
        steps = document._get_approval_steps(rule)
        self.assertEqual(len(steps), 1)
        action, groups = steps[0]
        self.assertEqual(action, 'approve')
        self.assertEqual(groups, self.category_a | self.category_b)

    def test_review_alone_is_not_an_approver(self):
        self.env['custom.approval.matrix.rule'].sudo().search([]).unlink()
        document = self._create_document()
        rule = self._create_rule(ENGINE_MODEL, 0.0, 0.0, a='review')
        # AM-2: a matched rule with no required approver is a direct pass, not
        # an error. A review-only rule therefore closes the document.
        self.assertEqual(document._get_approval_steps(rule), [])
        self._submit(document)
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')


@tagged('post_install', '-at_install')
class TestSequentialWorkflow(ApprovalTestCommon):
    """Legacy sequential mode, preserved for rules configured before AM-1."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0,
            a='both', b='review', c='review', mode='sequential',
        )

    def test_submit_creates_request_activity_and_log(self):
        document = self._create_document(amount=500.0)
        result = self._submit(document)

        self.assertTrue(result)
        self.assertEqual(document.approval_state, 'pending_review')
        self.assertEqual(document.current_approver_group_id, self.category_c)

        request = self._request_for(document)
        self.assertTrue(request)
        self.assertEqual(request.state, 'pending_review')
        self.assertEqual(request.current_approver_group_id, self.category_c)
        self.assertFalse(request.eligible_group_ids)
        self.assertEqual(request.requested_by_id, self.user_c)
        self.assertAlmostEqual(request.amount, document.amount_total)

        submitted = request.log_ids.filtered(
            lambda log: log.action == 'submitted')
        self.assertTrue(submitted)
        self.assertEqual(submitted.user_id, self.user_c)

        expected_users = self.category_c.sudo().user_ids.filtered('active')
        activities = self._activities_for(document)
        self.assertEqual(activities.mapped('user_id'), expected_users)
        self.assertTrue(all(
            activity.activity_type_id == self.env.ref(
                'custom_approval_matrix.mail_act_approval')
            for activity in activities
        ))

    def test_submit_requires_draft_state(self):
        document = self._create_document()
        self._submit(document)
        with self.assertRaisesRegex(UserError, "Only documents in draft"):
            self._submit(document)

        document.sudo().write({'approval_state': 'approved'})
        with self.assertRaisesRegex(UserError, "Only documents in draft"):
            self._submit(document)

    def test_review_and_approve_advance_and_clear(self):
        document = self._create_document(amount=1000.0)
        self._submit(document)
        request = self._request_for(document)

        # Category C reviews: the next step is category B review.
        self.assertTrue(document.with_user(self.user_c).action_review())
        self.assertEqual(document.approval_state, 'pending_review')
        self.assertEqual(document.current_approver_group_id, self.category_b)
        self.assertFalse(document.with_user(self.user_c).approval_can_review)
        with self.assertRaisesRegex(
                UserError, "You are not the current approver"):
            document.with_user(self.user_c).action_review()

        # Category B reviews: the next step is category A review.
        self.assertTrue(document.with_user(self.user_b).action_review())
        self.assertEqual(document.approval_state, 'pending_review')
        self.assertEqual(document.current_approver_group_id, self.category_a)
        self.assertFalse(document.with_user(self.user_b).approval_can_review)
        with self.assertRaisesRegex(
                UserError, "You are not the current approver"):
            document.with_user(self.user_b).action_review()

        # Category A reviews, then approves.
        self.assertTrue(document.with_user(self.user_a).action_review())
        self.assertEqual(document.approval_state, 'pending_approval')
        self.assertEqual(document.current_approver_group_id, self.category_a)
        self.assertTrue(document.with_user(self.user_a).action_approve())

        document.invalidate_recordset()
        request.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')
        self.assertFalse(document.current_approver_group_id)
        self.assertEqual(request.state, 'approved')
        self.assertFalse(request.current_approver_group_id)
        self.assertFalse(document.sudo().activity_ids)
        self.assertTrue(request.log_ids.filtered(
            lambda log: log.action == 'approved'))

    def test_review_activity_is_rescheduled_for_next_group(self):
        document = self._create_document()
        self._submit(document)
        self.assertTrue(self._activities_for(document, self.user_c))

        document.with_user(self.user_c).action_review()
        self.assertFalse(self._activities_for(document, self.user_c))
        self.assertTrue(self._activities_for(document, self.user_b))

    def test_reject_requires_reason_and_returns_to_draft(self):
        document = self._create_document(amount=750.0)
        self._submit(document)

        with self.assertRaisesRegex(UserError, "Please provide a rejection reason"):
            document.with_user(self.user_c).action_reject()

        document.sudo().write({'rejection_reason': 'Budget not approved'})
        self.assertTrue(document.with_user(self.user_c).action_reject())

        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'draft')
        self.assertFalse(document.current_approver_group_id)
        self.assertEqual(request.state, 'rejected')
        self.assertFalse(request.current_approver_group_id)
        self.assertFalse(document.sudo().activity_ids)
        rejected = request.log_ids.filtered(
            lambda log: log.action == 'rejected')
        self.assertEqual(rejected.notes, 'Budget not approved')


@tagged('post_install', '-at_install')
class TestUserException(ApprovalTestCommon):
    """User exceptions are additive and amount-scoped."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Sequential so the tests keep exercising "outside the current group".
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', c='review', mode='sequential')

    def _exception(self, user, can_review=True, can_approve=False,
                   min_amount=0.0, max_amount=0.0):
        return self.env['custom.approval.user.exception'].sudo().create({
            'user_id': user.id,
            'model_name': ENGINE_MODEL,
            'can_review': can_review,
            'can_approve': can_approve,
            'min_amount': min_amount,
            'max_amount': max_amount,
            'currency_id': self.currency.id,
            'company_id': self.company.id,
        })

    def test_user_outside_current_group_can_act(self):
        # Category B has no matrix action for review, so only the exception
        # can let it act on a step assigned to Category C.
        self._exception(self.user_b)
        document = self._create_document(amount=500.0)
        self._submit(document)

        self.assertTrue(document.with_user(self.user_b).action_review())
        self.assertEqual(document.approval_state, 'pending_approval')
        self.assertEqual(document.current_approver_group_id, self.category_a)

    def test_can_approve_exception_grants_outside_current_group(self):
        self._exception(self.user_b, can_review=False, can_approve=True)
        document = self._create_document(amount=500.0)
        self._submit(document)
        self.assertTrue(document.with_user(self.user_c).action_review())
        self.assertEqual(document.approval_state, 'pending_approval')
        self.assertEqual(document.current_approver_group_id, self.category_a)

        self.assertTrue(document.with_user(self.user_b).action_approve())
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')
        self.assertFalse(document.current_approver_group_id)

    def test_exception_respects_amount_bounds(self):
        self._exception(self.user_b, max_amount=100.0)
        document = self._create_document(amount=500.0)
        self._submit(document)

        self.assertFalse(
            document.with_user(self.user_b).check_user_can_review(
                ENGINE_MODEL, document.amount_total))
        with self.assertRaisesRegex(UserError, "not allowed to review"):
            document.with_user(self.user_b).action_review()

    def test_exception_is_additive_only(self):
        self._exception(self.user_b, can_review=True)
        self._exception(self.user_c, can_review=False)
        document = self._create_document(amount=500.0)

        self.assertTrue(document.with_user(self.user_c).check_user_can_review(
            ENGINE_MODEL, document.amount_total))

    def test_exception_does_not_admit_a_user_without_a_category(self):
        # AM-1: admission to the workflow is category-based, so a bare
        # exception row no longer grants rights to a user with no category.
        self._exception(self.user_plain, can_review=True, can_approve=True)
        document = self._create_document(amount=500.0)

        self.assertFalse(document.with_user(self.user_plain).check_user_can_review(
            ENGINE_MODEL, document.amount_total))
        self.assertFalse(document.with_user(self.user_plain).check_user_can_approve(
            ENGINE_MODEL, document.amount_total))


@tagged('post_install', '-at_install')
class TestAnyOneWorkflow(ApprovalTestCommon):
    """Any-one mode: one approval from any eligible category closes it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # No ``mode`` so the shipped default (any_one) is exercised.
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='approve')

    def test_submit_stores_the_eligible_set(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'pending_approval')
        self.assertEqual(request.state, 'pending_approval')
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)
        self.assertFalse(request.current_approver_group_id)
        self.assertFalse(request.approved_by_group_id)
        self.assertTrue(request.log_ids.filtered(
            lambda log: log.action == 'submitted'))

    def test_category_a_alone_closes_the_document(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        self.assertTrue(document.with_user(self.user_a).action_approve())

        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'approved')
        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.approved_by_group_id, self.category_a)
        self.assertFalse(document.sudo().activity_ids)

    def test_category_b_alone_closes_the_document(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        self.assertTrue(document.with_user(self.user_b).action_approve())

        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'approved')
        self.assertEqual(request.approved_by_group_id, self.category_b)

    def test_the_other_category_needs_no_second_approval(self):
        document = self._create_document(amount=900.0)
        self._submit(document)
        document.with_user(self.user_a).action_approve()

        document.invalidate_recordset()
        request = self._request_for(document)
        approved_logs = request.log_ids.filtered(
            lambda log: log.action == 'approved')
        self.assertEqual(len(approved_logs), 1)
        self.assertFalse(request.current_approver_group_id)

    def test_user_in_both_categories_has_one_vote(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        self.assertTrue(document.with_user(self.user_ab).action_approve())

        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'approved')
        self.assertEqual(len(request.log_ids.filtered(
            lambda log: log.action == 'approved')), 1)
        self.assertIn(request.approved_by_group_id,
                      self.category_a | self.category_b)

    def test_activities_go_to_every_eligible_group(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        expected = (self.category_a | self.category_b).sudo().user_ids.filtered(
            'active')
        activities = self._activities_for(document)
        self.assertEqual(set(activities.mapped('user_id').ids),
                         set(expected.ids))
        self.assertNotIn(self.user_d, activities.mapped('user_id'))

    def test_approval_notifies_only_the_other_category(self):
        document = self._create_document(amount=900.0)
        self._submit(document)
        # Activities exist for both eligible categories while pending.
        self.assertTrue(self._activities_for(document, self.user_a))
        self.assertTrue(self._activities_for(document, self.user_b))

        document.with_user(self.user_a).action_approve()
        document.invalidate_recordset()

        # A chatter note keeps the history readable on its own.
        notes = document.sudo().message_ids.filtered(
            lambda message: message.subtype_id == self.env.ref('mail.mt_note'))
        self.assertTrue(notes, "no chatter note was posted")

        # Audience: the other eligible category only, never the actor.
        request = self._request_for(document)
        recipients = document._get_notification_recipients(
            request, self.category_a)
        self.assertIn(self.user_b, recipients)
        self.assertIn(self.user_ab, recipients)
        self.assertNotIn(self.user_a, recipients)
        self.assertNotIn(self.user_d, recipients)

        # Evidence: a bell/e-mail notification exists for the other category.
        # Core excludes user_notification messages from ``message_ids``; the
        # addressed audience is asserted above because followers are added to
        # ``partner_ids`` by the mail framework.
        notify = self.env['mail.message'].sudo().search([
            ('model', '=', document._name),
            ('res_id', '=', document.id),
            ('message_type', '=', 'user_notification'),
        ])
        self.assertTrue(notify, "message_notify posted nothing")
        self.assertTrue(self.env['mail.notification'].sudo().search_count([
            ('mail_message_id', 'in', notify.ids),
            ('res_partner_id', '=', self.user_b.partner_id.id),
        ]), "no bell/email notification was created for the other category")

        # The decision clears the to-do list.
        self.assertFalse(self._activities_for(document))

    def test_review_button_is_never_available(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        self.assertFalse(document.with_user(self.user_a).approval_can_review)
        self.assertTrue(document.with_user(self.user_a).approval_can_approve)
        self.assertTrue(document.with_user(self.user_a).approval_can_reject)

    def test_non_eligible_category_cannot_approve(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        with self.assertRaisesRegex(UserError, "not allowed to approve"):
            document.with_user(self.user_c).action_approve()
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'pending_approval')


@tagged('post_install', '-at_install')
class TestAnyOneRights(ApprovalTestCommon):
    """Category admission, the System bypass and Category D."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', c='approve',
            can_create=True, d_can_create=True)

    def test_no_category_user_has_no_approval_rights(self):
        document = self._create_document(amount=100.0)
        self._submit(document)

        self.assertFalse(document.with_user(self.user_plain).check_user_can_create(
            ENGINE_MODEL))
        self.assertFalse(document.with_user(self.user_plain).check_user_can_review(
            ENGINE_MODEL, document.amount_total))
        self.assertFalse(document.with_user(self.user_plain).check_user_can_approve(
            ENGINE_MODEL, document.amount_total))
        with self.assertRaisesRegex(UserError, "not allowed to approve"):
            document.with_user(self.user_plain).action_approve()

    def test_system_group_bypasses_the_category_checks(self):
        document = self._create_document(amount=100.0)
        self.assertTrue(document.with_user(self.user_system).check_user_can_create(
            ENGINE_MODEL))
        self.assertTrue(document.with_user(self.user_system).check_user_can_review(
            ENGINE_MODEL, document.amount_total))
        self.assertTrue(document.with_user(self.user_system).check_user_can_approve(
            ENGINE_MODEL, document.amount_total))

    def test_category_d_can_create_and_never_approves(self):
        document = self._create_document(amount=100.0)
        self.assertTrue(document.with_user(self.user_d).check_user_can_create(
            ENGINE_MODEL))
        self.assertFalse(document.with_user(self.user_d).check_user_can_approve(
            ENGINE_MODEL, document.amount_total))
        self.assertFalse(document.with_user(self.user_d).check_user_can_review(
            ENGINE_MODEL, document.amount_total))

    def test_category_d_is_never_an_eligible_approver(self):
        document = self._create_document()
        rule = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='both', b='both', c='both')
        self.assertNotIn(self.category_d, document._get_eligible_groups(rule))
        self.assertEqual(document._get_eligible_groups(rule),
                         self.category_a | self.category_b | self.category_c)

    def test_create_rights_are_the_union_of_categories(self):
        # Category A cannot create, Category B can. A user holding both must
        # inherit the right from B; a first-match lookup on A would deny it.
        self.env['custom.approval.matrix.rule'].sudo().search([
            ('model_name', '=', ENGINE_MODEL),
        ]).unlink()
        self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='approve',
            can_create=False)
        self.env['custom.approval.matrix.rule'].sudo().create({
            'name': 'B can create',
            'model_name': ENGINE_MODEL,
            'currency_id': self.currency.id,
            'company_id': self.company.id,
            'category_b_can_create': True,
        })
        document = self._create_document(amount=100.0)

        self.assertFalse(document.with_user(self.user_a).check_user_can_create(
            ENGINE_MODEL))
        self.assertTrue(document.with_user(self.user_ab).check_user_can_create(
            ENGINE_MODEL))

    def test_legacy_request_still_resolves_through_its_current_group(self):
        document = self._create_document(amount=100.0)
        request = self.env['custom.approval.request'].sudo().create({
            'name': document.display_name,
            'res_model': document._name,
            'res_id': document.id,
            'state': 'pending_approval',
            'current_approver_group_id': self.category_a.id,
            'amount': document.amount_total,
            'currency_id': self.currency.id,
            'company_id': self.company.id,
            'requested_by_id': self.user_c.id,
        })
        document.sudo().write({'approval_state': 'pending_approval'})

        self.assertFalse(request.eligible_group_ids)
        self.assertTrue(document.with_user(self.user_a)._is_current_approver(
            'approve'))
        self.assertFalse(document.with_user(self.user_b)._is_current_approver(
            'approve'))

        # The recorded current approver can still close it even though the
        # rule itself is any-one now: a legacy request is never stranded.
        self.assertTrue(document.with_user(self.user_a).action_approve())
        document.invalidate_recordset()
        request.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')
        self.assertEqual(request.state, 'approved')


@tagged('post_install', '-at_install')
class TestAnyOneVetoWar(ApprovalTestCommon):
    """Rejection is a veto: the other category may still approve."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='approve')

    def _reject(self, document, user, reason='No'):
        document.sudo().write({'rejection_reason': reason})
        return document.with_user(user).action_reject()

    def test_b_veto_then_a_approves(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        self.assertTrue(self._reject(document, self.user_b, 'Too cheap'))
        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'pending_approval')
        self.assertEqual(request.state, 'pending_approval')
        self.assertEqual(request.eligible_group_ids,
                         self.category_a | self.category_b)
        # Only the category that has not vetoed is asked again.
        self.assertFalse(self._activities_for(document, self.user_b))
        self.assertTrue(self._activities_for(document, self.user_a))

        self.assertTrue(document.with_user(self.user_a).action_approve())
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')

    def test_a_veto_then_b_approves(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        self.assertTrue(self._reject(document, self.user_a, 'Not now'))
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'pending_approval')

        self.assertTrue(document.with_user(self.user_b).action_approve())
        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'approved')
        self.assertEqual(request.approved_by_group_id, self.category_b)

    def test_approval_then_veto_returns_to_pending(self):
        document = self._create_document(amount=900.0)
        self._submit(document)
        document.with_user(self.user_a).action_approve()
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')

        self.assertTrue(self._reject(document, self.user_b, 'Changed my mind'))
        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'pending_approval')
        self.assertEqual(request.state, 'pending_approval')
        self.assertFalse(request.approved_by_group_id)

        self.assertTrue(document.with_user(self.user_a).action_approve())
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')

    def test_three_flips_end_approved(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        document.with_user(self.user_a).action_approve()
        self._reject(document, self.user_b, 'veto 1')
        document.with_user(self.user_a).action_approve()
        self._reject(document, self.user_b, 'veto 2')
        document.with_user(self.user_a).action_approve()

        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'approved')
        self.assertEqual(request.state, 'approved')
        actions = request.log_ids.sorted('id').mapped('action')
        self.assertEqual(
            actions,
            ['submitted', 'approved', 'rejected', 'approved', 'rejected',
             'approved'])

    def test_all_categories_veto_returns_to_draft(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        self._reject(document, self.user_a, 'veto A')
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'pending_approval')

        self._reject(document, self.user_b, 'veto B')
        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'draft')
        self.assertEqual(request.state, 'rejected')
        self.assertFalse(document.sudo().activity_ids)

    def test_veto_requires_a_reason(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        with self.assertRaisesRegex(UserError, "Please provide a rejection reason"):
            document.with_user(self.user_b).action_reject()
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'pending_approval')

    def test_only_an_eligible_category_can_veto(self):
        document = self._create_document(amount=900.0)
        self._submit(document)

        with self.assertRaisesRegex(UserError, "not allowed to approve"):
            self._reject(document, self.user_c, 'not mine')
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'pending_approval')
        self.assertFalse(self._request_for(document).log_ids.filtered(
            lambda log: log.action == 'rejected'))


@tagged('post_install', '-at_install')
class TestAnyOneHostDocumentBoundary(ApprovalTestCommon):
    """The veto war is bounded only by a cancelled or finished document.

    AM-1.1 (2026-11-18, client answer Q8): a document that has already been
    approved and processed can still be rejected — a Sales Order that has become
    a Sales Order can still be rejected by Category B. The previous draft-state
    boundary was too strict and has been removed.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sale_rule = cls._create_rule(
            'sale.order', 0.0, 0.0, a='approve', b='approve')
        cls.account_rule = cls._create_rule(
            'account.move', 0.0, 0.0, a='approve', b='approve',
            can_create=False)

    def test_reject_on_a_processed_sale_order_keeps_it_pending(self):
        order = self._create_sale_order()
        order.with_user(self.user_c).action_submit_for_review()
        # Simulate the order having been confirmed and processed.
        order.sudo().write({'state': 'sale'})

        order.sudo().write({'rejection_reason': 'BOD changed its mind'})
        self.assertTrue(order.with_user(self.user_b).action_reject())

        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        # The host document is never touched by a reject.
        self.assertEqual(order.state, 'sale')
        self.assertEqual(self._request_for(order).state, 'pending_approval')

    def test_the_other_category_can_approve_a_processed_sale_order(self):
        order = self._create_sale_order()
        order.with_user(self.user_c).action_submit_for_review()
        order.sudo().write({'state': 'sale'})
        order.sudo().write({'rejection_reason': 'veto'})
        order.with_user(self.user_b).action_reject()

        self.assertTrue(order.with_user(self.user_a).action_approve())

        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        # Approving must not re-run confirm either.
        self.assertEqual(order.state, 'sale')

    def test_posted_invoice_can_be_rejected_then_approved(self):
        move = self._create_move()
        move.with_user(self.user_c).action_submit_for_review()
        move.with_user(self.user_a).action_approve()
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'approved')

        # Simulate the entry having been posted.
        move.sudo().write({'state': 'posted'})

        move.sudo().write({'rejection_reason': 'too late'})
        self.assertTrue(move.with_user(self.user_b).action_reject())
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'pending_approval')
        self.assertEqual(move.state, 'posted')

        self.assertTrue(move.with_user(self.user_a).action_approve())
        move.invalidate_recordset()
        self.assertEqual(move.approval_state, 'approved')
        self.assertEqual(move.state, 'posted')

    def test_three_flips_on_a_processed_document(self):
        order = self._create_sale_order()
        order.with_user(self.user_c).action_submit_for_review()
        order.sudo().write({'state': 'sale'})

        order.with_user(self.user_a).action_approve()
        order.sudo().write({'rejection_reason': 'flip 1'})
        order.with_user(self.user_b).action_reject()
        order.with_user(self.user_a).action_approve()
        order.sudo().write({'rejection_reason': 'flip 2'})
        order.with_user(self.user_b).action_reject()
        order.with_user(self.user_a).action_approve()

        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(order.state, 'sale')

    def test_cancelled_document_refuses_both(self):
        order = self._create_sale_order()
        order.with_user(self.user_c).action_submit_for_review()
        order.sudo().write({'state': 'cancel'})

        with self.assertRaisesRegex(UserError, "cancelled or finished"):
            order.with_user(self.user_a).action_approve()
        order.sudo().write({'rejection_reason': 'too late'})
        with self.assertRaisesRegex(UserError, "cancelled or finished"):
            order.with_user(self.user_b).action_reject()

    def test_cancelled_purchase_order_refuses_both(self):
        # ``purchase.order`` has no ``done`` state in Odoo 19; the ``done``
        # branch in ``_approval_document_usable`` is defensive only.
        self._create_rule('purchase.order', 0.0, 0.0, a='approve', b='approve')
        order = self._create_purchase_order()
        order.with_user(self.user_c).action_submit_for_review()
        order.sudo().write({'state': 'cancel'})

        with self.assertRaisesRegex(UserError, "cancelled or finished"):
            order.with_user(self.user_a).action_approve()

    def test_sale_order_in_sent_state_is_still_usable(self):
        order = self._create_sale_order()
        order.with_user(self.user_c).action_submit_for_review()
        order.sudo().write({'state': 'sent'})

        self.assertTrue(order.with_user(self.user_b).approval_can_approve)
        self.assertTrue(order.with_user(self.user_b).action_approve())
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'approved')
        self.assertEqual(order.state, 'sent')


@tagged('post_install', '-at_install')
class TestApprovalCurrency(ApprovalTestCommon):
    """AM-1.1: the amount is converted to company currency before matching.

    Client answer Q7 (2026-11-18): "Dikonversi ke rupiah terlebih dahulu".
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usd = cls.env['res.currency'].search([('name', '=', 'USD')], limit=1)

    def setUp(self):
        super().setUp()
        self.env['res.currency.rate'].sudo().search([
            ('currency_id', '=', self.usd.id),
        ]).unlink()

    def _rate(self, units_per_usd, date='2020-01-01'):
        """Create a USD rate expressed as "how many IDR one USD buys".

        ``res.currency.rate.rate`` stores the inverse (foreign units per one
        company unit), so 16,000 IDR per USD is stored as 1/16,000.
        """
        return self.env['res.currency.rate'].sudo().create({
            'currency_id': self.usd.id,
            'company_id': False,
            'rate': 1.0 / units_per_usd,
            'name': date,
        })

    def test_company_currency_needs_no_rate(self):
        self.env['custom.approval.matrix.rule'].sudo().search([]).unlink()
        self._create_rule(ENGINE_MODEL, 0.0, 0.0, a='approve')
        document = self._create_document(amount=100.0)

        self.assertEqual(document._get_approval_amount(), 100.0)

    def test_foreign_amount_is_converted_before_band_selection(self):
        self.env['custom.approval.matrix.rule'].sudo().search([]).unlink()
        self._create_rule('sale.order', 0.0, 300000000.0, a='approve')
        high = self._create_rule('sale.order', 300000001.0, 0.0, b='approve')
        self._rate(16000.0)

        order = self._create_sale_order(
            amount=20000.0, currency=self.usd, date_order='2026-06-01')

        self.assertEqual(order.currency_id, self.usd)
        converted = order._get_approval_amount()
        self.assertGreater(converted, 300000000.0)
        self.assertEqual(
            converted,
            self.usd._convert(
                order.amount_total, self.company.currency_id, self.company,
                order._get_approval_conversion_date()))
        self.assertEqual(
            order._get_approval_rule(order._name, converted), high)

    def test_missing_rate_raises_naming_the_currency(self):
        self.env['custom.approval.matrix.rule'].sudo().search([]).unlink()
        self._create_rule('sale.order', 0.0, 0.0, a='approve')

        order = self._create_sale_order(
            amount=20000.0, currency=self.usd, date_order='2026-06-01')

        with self.assertRaisesRegex(
                UserError, "No currency rate is configured for USD"):
            order.with_user(self.user_c).action_submit_for_review()
        self.assertFalse(self._request_for(order))

    def test_request_records_the_original_document_amount(self):
        self.env['custom.approval.matrix.rule'].sudo().search([]).unlink()
        self._create_rule('sale.order', 0.0, 0.0, a='approve', b='approve')
        self._rate(16000.0)

        order = self._create_sale_order(
            amount=20000.0, currency=self.usd, date_order='2026-06-01')
        order.with_user(self.user_c).action_submit_for_review()

        request = self._request_for(order)
        self.assertEqual(request.document_currency_id, self.usd)
        self.assertAlmostEqual(request.document_amount, order.amount_total,
                               places=2)
        self.assertEqual(request.currency_id, self.company.currency_id)
        self.assertEqual(
            request.amount,
            self.usd._convert(
                order.amount_total, self.company.currency_id, self.company,
                order._get_approval_conversion_date()))


@tagged('post_install', '-at_install')
class TestRoutingModel(ApprovalTestCommon):
    """AM-2: document class, creator category, escalation and direct pass."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other_module_doc = cls.env['custom.approval.document']

    def setUp(self):
        super().setUp()
        self.env['custom.approval.matrix.rule'].sudo().search([]).unlink()

    # -- specificity -----------------------------------------------------

    def test_exact_creator_and_class_beat_a_narrower_any_rule(self):
        narrow_any = self._create_rule(
            ENGINE_MODEL, 0.0, 100000000.0, a='approve')
        exact = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, b='approve',
            document_class='quotation', creator_category='c')

        rule = self.other_module_doc._get_approval_rule(
            ENGINE_MODEL, 50000000.0, 'quotation', 'c')

        self.assertEqual(rule, exact)
        self.assertNotEqual(rule, narrow_any)

    def test_exact_document_class_beats_a_narrower_any_rule(self):
        narrow_any = self._create_rule(
            ENGINE_MODEL, 0.0, 100000000.0, a='approve')
        by_class = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, b='approve', document_class='quotation')

        rule = self.other_module_doc._get_approval_rule(
            ENGINE_MODEL, 50000000.0, 'quotation', 'c')
        self.assertEqual(rule, by_class)
        self.assertNotEqual(rule, narrow_any)

    def test_narrower_band_wins_when_no_exact_dimension_matches(self):
        broad = self._create_rule(ENGINE_MODEL, 0.0, 0.0, a='approve')
        narrow = self._create_rule(
            ENGINE_MODEL, 0.0, 100000000.0, b='approve')

        rule = self.other_module_doc._get_approval_rule(
            ENGINE_MODEL, 50000000.0, 'quotation', 'c')
        self.assertEqual(rule, narrow)
        self.assertNotEqual(rule, broad)

    def test_lowest_id_breaks_a_full_tie(self):
        first = self._create_rule(ENGINE_MODEL, 0.0, 0.0, a='approve')
        self._create_rule(ENGINE_MODEL, 0.0, 0.0, b='approve')
        rule = self.other_module_doc._get_approval_rule(
            ENGINE_MODEL, 10.0, 'any', 'any')
        self.assertEqual(rule, first)

    def test_any_any_rule_still_matches_everything(self):
        rule = self._create_rule(ENGINE_MODEL, 0.0, 0.0, a='approve')
        self.assertEqual(rule.document_class, 'any')
        self.assertEqual(rule.creator_category, 'any')
        for document_class, creator in (
                ('any', 'any'), ('quotation', 'c'), ('invoice', 'b')):
            self.assertEqual(
                self.other_module_doc._get_approval_rule(
                    ENGINE_MODEL, 10.0, document_class, creator),
                rule)

    def test_creator_d_rule_and_creator_c_rule_are_distinct(self):
        rule_d = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, b='approve',
            document_class='any', creator_category='d')
        rule_c = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve',
            document_class='any', creator_category='c')

        self.assertEqual(
            self.other_module_doc._get_approval_rule(
                ENGINE_MODEL, 10.0, 'any', 'd'), rule_d)
        self.assertEqual(
            self.other_module_doc._get_approval_rule(
                ENGINE_MODEL, 10.0, 'any', 'c'), rule_c)

    # -- creator resolution ----------------------------------------------

    def test_creator_category_uses_the_highest_category(self):
        document = self._create_document(creator=self.user_ab)
        self.assertEqual(document._get_approval_creator_category(), 'a')

    def test_creator_category_of_a_d_user(self):
        document = self._create_document(creator=self.user_d)
        self.assertEqual(document._get_approval_creator_category(), 'd')

    def test_creator_category_falls_back_to_the_submitter(self):
        # Created by the system user (no category) then submitted by a C user.
        document = self._create_document(creator=self.user_system)
        self.assertFalse(document._get_approval_creator_category())
        document.with_user(self.user_c)
        self.assertEqual(
            document.with_user(self.user_c)._get_approval_creator_category(),
            'c')

    # -- required / escalation / direct pass -----------------------------

    def test_escalation_is_eligible_but_not_required(self):
        rule = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='escalation', b='approve',
            creator_category='c')
        required, escalation = self.other_module_doc._get_rule_action_groups(
            rule, 'c')
        self.assertEqual(required, self.category_b)
        self.assertEqual(escalation, self.category_a)
        self.assertEqual(
            self.other_module_doc._get_eligible_groups(rule, 'c'),
            self.category_a | self.category_b)

    def test_segregation_of_duties_removes_the_creator_category(self):
        rule = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', b='approve',
            creator_category='b')
        required, escalation = self.other_module_doc._get_rule_action_groups(
            rule, 'b')
        self.assertEqual(required, self.category_a)
        self.assertNotIn(self.category_b, required | escalation)

    def test_direct_pass_when_no_category_is_required(self):
        rule = self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='escalation',
            creator_category='b')
        document = self._create_document(amount=500.0, creator=self.user_b)
        self.assertEqual(document._get_approval_steps(rule, 'b'), [])

        document.with_user(self.user_b).action_submit_for_review()

        document.invalidate_recordset()
        request = self._request_for(document)
        self.assertEqual(document.approval_state, 'approved')
        self.assertEqual(request.state, 'approved')
        self.assertFalse(request.approved_by_group_id)
        # The escalation category stays eligible for a later veto.
        self.assertEqual(request.eligible_group_ids, self.category_a)
        notes = request.log_ids.mapped('notes')
        self.assertIn(
            'Submitted and approved; no approver is required for this document.',
            notes)

    def test_direct_pass_snapshots_class_and_creator(self):
        # The engine document has no model-specific class, so it resolves to
        # 'any' and the rule routes on the creator only.
        self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, b='approve', creator_category='c')
        document = self._create_document(amount=500.0, creator=self.user_c)
        document.with_user(self.user_c).action_submit_for_review()

        request = self._request_for(document)
        self.assertEqual(request.document_class, 'any')
        self.assertEqual(request.creator_category, 'c')
        self.assertEqual(document._get_approval_document_class(), 'any')

    def test_no_matching_rule_still_raises(self):
        document = self._create_document(amount=500.0)
        with self.assertRaisesRegex(UserError, "No approval rule is configured"):
            self._submit(document)

    def test_matching_rule_with_only_escalation_direct_passes(self):
        self._create_rule(ENGINE_MODEL, 0.0, 0.0, a='escalation')
        document = self._create_document(amount=500.0)
        self._submit(document)
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')

    # -- create rights ---------------------------------------------------

    def test_create_right_is_class_aware(self):
        self._create_rule(
            ENGINE_MODEL, 0.0, 300000000.0, c='approve', can_create=True,
            document_class='quotation', creator_category='c')
        document = self._create_document()
        self.assertTrue(document.with_user(self.user_c).check_user_can_create(
            ENGINE_MODEL, 100000000.0, 'quotation'))
        # A different class does not inherit the grant.
        self.assertFalse(document.with_user(self.user_c).check_user_can_create(
            ENGINE_MODEL, 100000000.0, 'invoice'))

    def test_create_right_is_amount_aware(self):
        self._create_rule(
            ENGINE_MODEL, 0.0, 300000000.0, c='approve', can_create=True,
            document_class='any')
        document = self._create_document()
        self.assertTrue(document.with_user(self.user_c).check_user_can_create(
            ENGINE_MODEL, 200000000.0, 'quotation'))
        self.assertFalse(document.with_user(self.user_c).check_user_can_create(
            ENGINE_MODEL, 400000000.0, 'quotation'))

    def test_create_right_keeps_the_two_argument_call(self):
        self._create_rule(ENGINE_MODEL, 0.0, 0.0, c='approve', can_create=True)
        document = self._create_document()
        self.assertTrue(document.with_user(self.user_c).check_user_can_create(
            ENGINE_MODEL))


@tagged('post_install', '-at_install')
class TestSubmitChatterWording(ApprovalTestCommon):
    """The submit note reads as prose, not as a workflow stage label.

    ``_get_step_label`` returns "Approve"/"Review" because the log view uses it
    as a stage name. Interpolating that label into the submit sentence used to
    produce "Submitted for Approve.".
    """

    def _chatter_bodies(self, document):
        return document.sudo().message_ids.mapped('body')

    def test_any_one_submit_says_submitted_for_approval(self):
        self._create_rule(ENGINE_MODEL, 0.0, 0.0, b='approve')
        document = self._create_document(
            amount=200000000.0, creator=self.user_c)
        self._submit(document)

        request = self._request_for(document)
        self.assertEqual(
            request.log_ids.mapped('notes'), ['Submitted for approval.'])
        bodies = self._chatter_bodies(document)
        self.assertTrue(
            any('Submitted for approval.' in body for body in bodies),
            "the submit chatter note is missing from %r" % (bodies,))
        for body in bodies:
            self.assertNotIn('Submitted for Approve.', body)
        # The stage label itself is unchanged: only the prose was corrected.
        self.assertEqual(document._get_step_label('approve'), 'Approve')

    def test_sequential_review_submit_says_submitted_for_review(self):
        self._create_rule(
            ENGINE_MODEL, 0.0, 0.0, b='review', a='approve',
            mode='sequential')
        document = self._create_document(amount=200000000.0)
        self._submit(document)

        request = self._request_for(document)
        self.assertEqual(
            request.log_ids.mapped('notes'), ['Submitted for review.'])
        bodies = self._chatter_bodies(document)
        self.assertTrue(
            any('Submitted for review.' in body for body in bodies),
            "the submit chatter note is missing from %r" % (bodies,))
        for body in bodies:
            self.assertNotIn('Submitted for Approve.', body)
        self.assertEqual(document._get_step_label('review'), 'Review')

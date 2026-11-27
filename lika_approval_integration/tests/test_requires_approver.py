from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.custom_approval_matrix.tests.common import ApprovalTestCommon


@tagged('post_install', '-at_install')
class TestApprovalRequiresApprover(ApprovalTestCommon):
    """UAT note 1: the Submit button must follow the engine's direct pass.

    ``approval_requires_approver`` is only a visibility gate. The invariant is
    that, for a fresh draft, the field equals "action_submit_for_review would
    approve immediately", so hiding the button can never disagree with the
    engine. The seeded rules are the subject; they are never unlinked here.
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
            'name': 'UAT note 1 project',
        })

    def setUp(self):
        super().setUp()
        # The no-rate scenario needs a database with no USD rate at all.
        self.env['res.currency.rate'].sudo().search([
            ('currency_id', '=', self.usd.id),
        ]).unlink()

    # -- document factories ---------------------------------------------

    def _quotation(self, amount, creator):
        return self._create_sale_order(
            amount=amount, creator=creator, user=creator, no_tax=True)

    def _overhead_po(self, amount, creator):
        return self._create_purchase_order(
            amount=amount, creator=creator, no_tax=True)

    def _project_po(self, amount, creator):
        return self._create_purchase_order(
            amount=amount, creator=creator, project=self.project, no_tax=True)

    def _invoice(self, amount, creator):
        return self._create_invoice(
            amount=amount, creator=creator, no_tax=True)

    def _assert_engine_agrees(self, document, creator, expected, label):
        """The field and a real submit must reach the same decision."""
        document.invalidate_recordset(['approval_requires_approver'])
        self.assertIs(document.approval_requires_approver, expected, label)
        document.with_user(creator).sudo().action_submit_for_review()
        document.invalidate_recordset()
        if expected:
            self.assertEqual(document.approval_state, 'pending_approval', label)
        else:
            self.assertEqual(document.approval_state, 'approved', label)

    # -- 1. the invariant over the seeded matrix -------------------------

    def test_field_matches_engine_outcome_over_the_seeded_matrix(self):
        M = self.M
        rows = (
            ('quotation 200M by A', 'quotation', 200 * M, self.user_a, False),
            ('quotation 200M by B', 'quotation', 200 * M, self.user_b, False),
            ('quotation 200M by C', 'quotation', 200 * M, self.user_c, True),
            ('quotation 200M by D', 'quotation', 200 * M, self.user_d, True),
            ('quotation exactly 300M by B', 'quotation', 300 * M,
             self.user_b, False),
            ('quotation 300,000,001 by B', 'quotation', 300 * M + 1,
             self.user_b, True),
            ('overhead PO by A', 'overhead', 100 * M, self.user_a, False),
            ('overhead PO by B', 'overhead', 100 * M, self.user_b, False),
            ('overhead PO by C', 'overhead', 100 * M, self.user_c, True),
            ('project PO 49M by B', 'project', 49 * M, self.user_b, False),
            ('project PO exactly 50M by B', 'project', 50 * M,
             self.user_b, False),
            ('project PO 50,000,001 by B', 'project', 50 * M + 1,
             self.user_b, True),
            ('invoice 200M by B', 'invoice', 200 * M, self.user_b, False),
            ('invoice 200M by C', 'invoice', 200 * M, self.user_c, True),
        )
        builders = {
            'quotation': self._quotation,
            'overhead': self._overhead_po,
            'project': self._project_po,
            'invoice': self._invoice,
        }
        for label, kind, amount, creator, expected in rows:
            with self.subTest(row=label):
                document = builders[kind](amount, creator)
                self._assert_engine_agrees(
                    document, creator, expected, label)

    # -- 2. the two exact boundaries ------------------------------------

    def test_boundaries_resolve_to_the_lower_band_and_hide_the_button(self):
        order = self._quotation(300 * self.M, self.user_b)
        self.assertEqual(
            order._get_approval_rule(
                order._name, order._get_approval_amount(),
                order._get_approval_document_class(),
                order._get_approval_creator_category()),
            self.env.ref(self.REF + 'quotation_created_by_b'))
        self.assertFalse(order.approval_requires_approver)
        self.assertTrue(self._quotation(
            300 * self.M + 1, self.user_b).approval_requires_approver)

        po = self._project_po(50 * self.M, self.user_b)
        self.assertEqual(
            po._get_approval_rule(
                po._name, po._get_approval_amount(),
                po._get_approval_document_class(),
                po._get_approval_creator_category()),
            self.env.ref(self.REF + 'po_project_under_50m_created_by_b'))
        self.assertFalse(po.approval_requires_approver)
        self.assertTrue(self._project_po(
            50 * self.M + 1, self.user_b).approval_requires_approver)

    # -- 3. the creator decides, not the viewer -------------------------

    def test_creator_category_is_used_instead_of_the_viewer(self):
        # C creates a <=300M quotation: B is required, so True even when an A
        # user is the one opening the draft.
        created_by_c = self._quotation(200 * self.M, self.user_c)
        created_by_c.invalidate_recordset(['approval_requires_approver'])
        self.assertTrue(
            created_by_c.with_user(self.user_a).approval_requires_approver)

        # A creates a <=300M quotation: direct pass, so False even when a C
        # user opens it. Reading env.user here would wrongly return True.
        created_by_a = self._quotation(200 * self.M, self.user_a)
        created_by_a.invalidate_recordset(['approval_requires_approver'])
        self.assertFalse(
            created_by_a.with_user(self.user_c).approval_requires_approver)

    # -- 4. no rule: fail-safe and the explicit submit error -------------

    def test_d_created_account_move_without_a_rule_returns_true(self):
        # 400M is outside the human staging rule's 0..300M band and no seeded
        # row exists for a D-created invoice, so the engine has no rule at all.
        move = self._invoice(400 * self.M, self.user_d)
        move.invalidate_recordset(['approval_requires_approver'])
        self.assertIs(move.approval_requires_approver, True)
        with self.assertRaisesRegex(
                UserError, "No approval rule is configured"):
            move.with_user(self.user_d).sudo().action_submit_for_review()
        self.assertFalse(self._request_for(move))

    # -- 5. missing currency rate: form read never raises ----------------

    def test_usd_draft_without_a_rate_returns_true_and_the_form_reads(self):
        order = self._create_sale_order(
            amount=20000.0, currency=self.usd, date_order='2026-06-01',
            creator=self.user_c, no_tax=True)
        self.assertEqual(order.currency_id, self.usd)
        with self.assertRaisesRegex(
                UserError, "No currency rate is configured for USD"):
            order._get_approval_amount()

        order.invalidate_recordset(['approval_requires_approver'])
        values = order.with_user(self.user_c).read(
            ['approval_requires_approver'])
        self.assertIs(values[0]['approval_requires_approver'], True)

        arch = self.env['sale.order'].with_user(
            self.user_c).get_view(view_type='form')['arch']
        self.assertIn('not approval_requires_approver', arch)

    # -- 6. all three forms load and carry the new condition -------------

    def test_three_forms_load_with_the_new_invisible_condition(self):
        for model in ('sale.order', 'purchase.order', 'account.move'):
            with self.subTest(model=model):
                arch = self.env[model].get_view(view_type='form')['arch']
                self.assertIn('name="approval_requires_approver"', arch)
                self.assertIn('not approval_requires_approver', arch)

    # -- 7. no behavioural regression -----------------------------------

    def test_field_is_non_stored_readonly_and_never_exported(self):
        field = self.env['sale.order']._fields['approval_requires_approver']
        self.assertFalse(field.store)
        self.assertTrue(field.readonly)
        self.assertFalse(field.exportable)

        # Reading the field must not move the workflow, create a request or
        # leak into a list view.
        order = self._quotation(200 * self.M, self.user_c)
        self.assertEqual(order.approval_state, 'draft')
        order.approval_requires_approver
        order.invalidate_recordset(['approval_requires_approver'])
        order.approval_requires_approver
        self.assertEqual(order.approval_state, 'draft')
        self.assertFalse(self._request_for(order))

        for model in ('sale.order', 'purchase.order', 'account.move'):
            with self.subTest(model=model):
                arch = self.env[model].get_view(view_type='list')['arch']
                self.assertNotIn('approval_requires_approver', arch)

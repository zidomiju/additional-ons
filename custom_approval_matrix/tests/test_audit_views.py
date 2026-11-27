from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .common import ApprovalTestCommon

ENGINE_MODEL = 'custom.approval.document'
REQUEST = 'custom.approval.request'
M = 1000000.0


@tagged('post_install', '-at_install')
class TestApprovalRequestAuditViews(ApprovalTestCommon):
    """Read-only audit screen for the approval ledger.

    The request is the matrix audit trail, so a Category B auditor must be able
    to find a cancelled (invalidated) request, read its amount and open its
    decision log without being able to write the record.

    The seeded matrix is kept (``_unlink_rules = False``) because the
    invalidation flow needs the shipped sale.order rules. Tests that need a
    sale order skip when this module is installed without the integration.
    """

    _unlink_rules = False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _filter_domain(self, name):
        """Return the domain of a search-view filter by name."""
        view = self.env.ref(
            'custom_approval_matrix.view_custom_approval_request_search')
        arch = etree.fromstring(view.arch)
        node = arch.xpath("//filter[@name='%s']" % name)[0]
        return safe_eval(node.get('domain'))

    def _request_view_arch(self, view_type, user=None):
        user = user or self.user_b
        views = self.env[REQUEST].with_user(user).get_views([
            (False, view_type),
        ])
        return views['views'][view_type]['arch']

    def _create_request(self, model_name, res_id, state='pending_approval',
                        amount=100.0, user=None):
        return self.env[REQUEST].sudo().create({
            'name': 'Audit test request',
            'res_model': model_name,
            'res_id': res_id,
            'state': state,
            'requested_by_id': (user or self.user_c).id,
            'amount': amount,
            'currency_id': self.currency.id,
            'company_id': self.company.id,
        })

    def _approve(self, document, user):
        self.assertTrue(document.with_user(user).action_approve())
        document.invalidate_recordset()
        self.assertEqual(document.approval_state, 'approved')

    def _require_sale_flow(self):
        if 'sale.order' not in self.env:
            self.skipTest("sale.order is not installed")
        if 'approval_state' not in self.env['sale.order']._fields:
            self.skipTest(
                "lika_approval_integration is not installed; the sale order "
                "confirmation gate is unavailable")
        if not self.env['custom.approval.matrix.rule'].sudo().search_count([
                ('model_name', '=', 'sale.order'),
                ('approval_mode', '=', 'any_one')]):
            self.skipTest("the seeded sale.order matrix is not present")

    def _invalidate_flow(self):
        """Run the 200M -> 400M quotation flow from the invalidation suite.

        Returns the order, the cancelled 200M request and the new 400M request
        that is left Pending Approval.
        """
        self._require_sale_flow()
        order = self._create_sale_order(
            amount=200 * M, creator=self.user_c, user=self.user_c,
            no_tax=True)
        self.env['ir.attachment'].sudo().create({
            'name': 'PO_audit_view.txt',
            'res_model': order._name,
            'res_id': order.id,
            'datas': 'QVVESVRWSUVX',
        })
        self.assertTrue(order.with_user(self.user_c).action_confirm())
        order.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')

        old_request = self._request_for(order)
        self._approve(order, self.user_b)
        old_request.invalidate_recordset()
        self.assertEqual(old_request.state, 'approved')
        self.assertAlmostEqual(old_request.amount, 200 * M, places=2)

        order.order_line[:1].write({'price_unit': 400 * M})
        order.invalidate_recordset()
        self.assertAlmostEqual(order.amount_total, 400 * M, places=2)
        self.assertTrue(order.with_user(self.user_c).action_confirm())
        order.invalidate_recordset()

        new_request = self._request_for(order)
        old_request.invalidate_recordset()
        new_request.invalidate_recordset()
        self.assertEqual(order.approval_state, 'pending_approval')
        self.assertEqual(old_request.state, 'cancelled')
        self.assertEqual(new_request.state, 'pending_approval')
        self.assertAlmostEqual(new_request.amount, 400 * M, places=2)
        return order, old_request, new_request

    # ------------------------------------------------------------------
    # 1. Arch smoke
    # ------------------------------------------------------------------

    def test_list_form_and_search_load_for_category_b_and_system(self):
        for user in (self.user_b, self.user_system):
            with self.subTest(user=user.login):
                list_arch = self._request_view_arch('list', user)
                form_arch = self._request_view_arch('form', user)
                search_arch = self._request_view_arch('search', user)

                list_node = etree.fromstring(list_arch)
                names = {
                    field.get('name')
                    for field in list_node.xpath('//field')
                }
                self.assertIn('state', names)
                self.assertIn('document_ref', names)
                self.assertIn('amount', names)
                self.assertIn('currency_id', names)
                self.assertEqual(list_node.get('create'), 'false')
                self.assertEqual(list_node.get('edit'), 'false')
                self.assertEqual(list_node.get('delete'), 'false')

                form_node = etree.fromstring(form_arch)
                self.assertTrue(form_node.xpath("//field[@name='log_ids']"))
                self.assertEqual(form_node.get('create'), 'false')
                self.assertEqual(form_node.get('edit'), 'false')
                self.assertEqual(form_node.get('delete'), 'false')

                search_node = etree.fromstring(search_arch)
                self.assertTrue(search_node.xpath(
                    "//filter[@name='cancelled']"))
                self.assertTrue(search_node.xpath(
                    "//filter[@name='pending_review']"))
                self.assertTrue(search_node.xpath(
                    "//filter[@name='pending_approval']"))
                self.assertTrue(search_node.xpath(
                    "//filter[@name='group_document_class']"))

    def test_state_badge_decorations_cover_every_audit_state(self):
        arch = etree.fromstring(self._request_view_arch('list'))
        state = arch.xpath("//field[@name='state']")[0]
        self.assertEqual(state.get('widget'), 'badge')
        self.assertEqual(state.get('decoration-success'), "state == 'approved'")
        self.assertEqual(state.get('decoration-danger'), "state == 'rejected'")
        self.assertEqual(state.get('decoration-muted'), "state == 'cancelled'")
        self.assertEqual(
            state.get('decoration-warning'),
            "state in ('pending_review', 'pending_approval')")

    # ------------------------------------------------------------------
    # 2. Invalidation visibility (the point of the ticket)
    # ------------------------------------------------------------------

    def test_cancelled_filter_finds_the_invalidated_request(self):
        order, old_request, new_request = self._invalidate_flow()
        Request = self.env[REQUEST].with_user(self.user_b)
        base = [
            ('res_model', '=', 'sale.order'),
            ('res_id', '=', order.id),
        ]

        cancelled = Request.search(base + self._filter_domain('cancelled'))
        self.assertEqual(cancelled, old_request)
        self.assertAlmostEqual(cancelled.amount, 200 * M, places=2)
        self.assertEqual(cancelled.state, 'cancelled')

        pending_review = Request.search(
            base + self._filter_domain('pending_review'))
        self.assertFalse(pending_review)

        pending_approval = Request.search(
            base + self._filter_domain('pending_approval'))
        self.assertEqual(pending_approval, new_request)
        self.assertAlmostEqual(pending_approval.amount, 400 * M, places=2)

        approved = Request.search(base + self._filter_domain('approved'))
        self.assertFalse(approved)

        # Approve the new 400M request: it now shows under Approved while the
        # 200M request stays under Cancelled and never returns to Approved.
        self._approve(order, self.user_a)
        new_request.invalidate_recordset()
        old_request.invalidate_recordset()
        approved = Request.search(base + self._filter_domain('approved'))
        self.assertEqual(approved, new_request)
        self.assertAlmostEqual(approved.amount, 400 * M, places=2)

        cancelled = Request.search(base + self._filter_domain('cancelled'))
        self.assertEqual(cancelled, old_request)
        self.assertEqual(old_request.state, 'cancelled')

    # ------------------------------------------------------------------
    # 3. Reference resolution and deletion safety
    # ------------------------------------------------------------------

    def test_document_ref_resolves_the_sale_order_and_is_readonly(self):
        self._require_sale_flow()
        order = self._create_sale_order(user=self.user_c)
        request = self._create_request('sale.order', order.id)

        field = self.env[REQUEST].fields_get(['document_ref'])['document_ref']
        self.assertEqual(field['type'], 'reference')
        self.assertTrue(field['readonly'])

        self.assertEqual(request.document_ref, order)
        self.assertEqual(
            request.with_user(self.user_b).read(['document_ref'])[0][
                'document_ref'],
            'sale.order,%s' % order.id,
        )

        # A request whose source record was deleted returns an empty reference
        # and the read does not raise.
        doomed = self._create_sale_order(user=self.user_c)
        orphan = self._create_request('sale.order', doomed.id)
        self.assertTrue(orphan.document_ref)
        doomed.sudo().unlink()
        orphan.invalidate_recordset()
        self.assertFalse(orphan.document_ref)
        self.assertFalse(
            orphan.with_user(self.user_b).read(['document_ref'])[0][
                'document_ref'])

    # ------------------------------------------------------------------
    # 4. A model absent from the registry
    # ------------------------------------------------------------------

    def test_missing_registry_model_does_not_break_selection_or_form(self):
        request = self._create_request('ghost.model', 1)

        selection = self.env[REQUEST]._selection_document_ref()
        models = [model_name for model_name, _label in selection]
        self.assertNotIn('ghost.model', models)
        for model_name in models:
            self.assertIn(model_name, self.env)
        self.assertIn('sale.order', models)

        self.assertFalse(request.document_ref)
        values = request.with_user(self.user_b).read([
            'name', 'document_ref', 'state'])
        self.assertFalse(values[0]['document_ref'])

        arch = self._request_view_arch('form')
        self.assertIn('document_ref', arch)

    # ------------------------------------------------------------------
    # 5. The cancelled request keeps its decision log
    # ------------------------------------------------------------------

    def test_cancelled_request_keeps_and_renders_its_approval_logs(self):
        _order, old_request, _new_request = self._invalidate_flow()
        old_request.invalidate_recordset()
        logs = old_request.log_ids
        self.assertTrue(logs)
        self.assertIn('submitted', logs.mapped('action'))
        self.assertIn('approved', logs.mapped('action'))

        log_field = etree.fromstring(
            self._request_view_arch('form')).xpath(
                "//field[@name='log_ids']")[0]
        self.assertEqual(log_field.get('readonly'), '1')
        self.assertEqual(
            {column.get('name')
             for column in log_field.xpath('.//field')},
            {'timestamp', 'user_id', 'action', 'notes'},
        )

        data = old_request.with_user(self.user_b).web_read({
            'name': {},
            'state': {},
            'log_ids': {'fields': {
                'timestamp': {},
                'user_id': {},
                'action': {},
                'notes': {},
            }},
        })[0]
        self.assertEqual(data['state'], 'cancelled')
        self.assertEqual(len(data['log_ids']), len(logs))
        self.assertEqual(
            {log['action'] for log in data['log_ids']},
            {'submitted', 'approved'},
        )

    # ------------------------------------------------------------------
    # 6. Menu groups
    # ------------------------------------------------------------------

    def test_audit_menu_is_visible_to_a_b_c_and_system_only(self):
        expected = (
            self.category_a | self.category_b | self.category_c
            | self.env.ref('base.group_system')
        )
        root = self.env.ref(
            'custom_approval_matrix.menu_approval_request_root')
        item = self.env.ref(
            'custom_approval_matrix.menu_approval_request_all')

        self.assertEqual(root.group_ids, expected)
        self.assertEqual(item.group_ids, expected)
        self.assertNotIn(self.category_d, root.group_ids)
        self.assertNotIn(self.category_d, item.group_ids)

        # The configuration root stays system-only.
        self.assertEqual(
            self.env.ref('custom_approval_matrix.menu_approval_root').group_ids,
            self.env.ref('base.group_system'),
        )

        action = self.env.ref(
            'custom_approval_matrix.action_custom_approval_request')
        self.assertEqual(item.action, action)
        self.assertEqual(item.parent_id, root)
        self.assertEqual(
            safe_eval(action.context),
            {'create': False, 'edit': False, 'delete': False},
        )

    # ------------------------------------------------------------------
    # 7. Read-only guarantee
    # ------------------------------------------------------------------

    def test_category_b_can_read_but_not_write_the_request(self):
        request = self._create_request(ENGINE_MODEL, 999999)

        self.assertTrue(request.with_user(self.user_b).read(['name', 'state']))
        with self.assertRaises(AccessError):
            request.with_user(self.user_b).write({'name': 'Tampered'})
        with self.assertRaises(AccessError):
            self.env[REQUEST].with_user(self.user_b).create({
                'name': 'Injected request',
                'res_model': ENGINE_MODEL,
                'res_id': 999998,
                'amount': 1.0,
                'currency_id': self.currency.id,
                'company_id': self.company.id,
            })
        with self.assertRaises(AccessError):
            request.with_user(self.user_b).unlink()

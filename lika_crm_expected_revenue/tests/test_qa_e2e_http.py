import json

from odoo.tools import html2plaintext
from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestExpectedRevenueHttpQa(HttpCase):
    """HTTP end-to-end QA gate for feature 10.1.

    Everything after ``setUpClass`` goes through the real web stack: a real
    salesperson session, a JSON-RPC call to ``/web/session/authenticate`` and
    JSON-RPC calls to ``/web/dataset/call_kw``. Assertions are made on the
    JSON-RPC payloads, not only on the ORM.

    Fixtures are built here with the ORM and never read from pre-existing
    business records. The company is created for this suite: a new company
    defers the chart-template load of its parent to the precommit hook
    (``res.company.create``), so the pending hook is run before the tax is
    created; otherwise the load replaces the tax later and the tax id becomes
    invalid.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({
            'name': 'QA E2E Expected Revenue Co',
            'currency_id': cls.env.company.currency_id.id,
            'country_id': (cls.env.company.country_id.id
                           or cls.env.ref('base.id').id),
        })
        # Apply the deferred chart-template load of the new company now.
        cls.env.cr.precommit.run()

        cls.partner = cls.env['res.partner'].create({
            'name': 'QA E2E Expected Revenue Customer',
            'company_id': cls.company.id,
        })
        cls.product = cls.env['product.product'].create({
            'name': 'QA E2E Expected Revenue Service',
            'type': 'service',
            'list_price': 100.0,
            'company_id': cls.company.id,
        })
        cls.tax_group = cls.env['account.tax.group'].create({
            'name': 'QA E2E Expected Revenue Taxes',
            'company_id': cls.company.id,
        })
        cls.tax = cls.env['account.tax'].create({
            'name': 'QA E2E Expected Revenue 11%',
            'amount': 11.0,
            'amount_type': 'percent',
            'type_tax_use': 'sale',
            'company_id': cls.company.id,
            'tax_group_id': cls.tax_group.id,
        })

        # USD pricelist fixture: kept for the manual currency-rate scenario
        # (checklist step 8) and for future rate-trigger E2E coverage. It is
        # not used by the four assertions below.
        cls.usd = cls.env.ref('base.USD')
        if not cls.usd.active:
            cls.usd.sudo().write({'active': True})
        cls.usd_pricelist = cls.env['product.pricelist'].create({
            'name': 'QA E2E Expected Revenue USD',
            'currency_id': cls.usd.id,
            'company_id': cls.company.id,
        })

        cls.sp_login = 'qa_e2e_salesperson'
        cls.sp_password = 'qa-e2e-password'
        user_vals = {}
        # lika_sequence makes initials required on users; other databases may
        # not have the field at all.
        if 'initials' in cls.env['res.users']._fields:
            user_vals['initials'] = 'ZH'
        cls.salesperson = new_test_user(
            cls.env,
            login=cls.sp_login,
            password=cls.sp_password,
            name='QA E2E Salesperson',
            groups='base.group_user,sales_team.group_sale_salesman',
            company_id=cls.company.id,
            lang='en_US',
            **user_vals,
        )
        cls.salesperson_id = cls.salesperson.id
        cls.company_id = cls.company.id
        cls.partner_id = cls.partner.id
        cls.product_id = cls.product.id
        cls.tax_id = cls.tax.id
        cls.note_subtype_id = cls.env.ref('mail.mt_note').id

        # Control opportunity for the "no opportunity" case: created with the
        # ORM, never touched by the flows under test.
        cls.control_lead = cls.env['crm.lead'].create({
            'name': 'QA E2E Control Opportunity',
            'type': 'opportunity',
            'company_id': cls.company.id,
            'partner_id': cls.partner.id,
            'user_id': cls.salesperson.id,
            'expected_revenue': 0.0,
        })
        cls.control_lead_id = cls.control_lead.id

        # Optional approval/production gates, tolerated exactly as the ORM
        # suite does.
        cls.has_approval_state = 'approval_state' in cls.env['sale.order']._fields
        cls.has_so_validation = bool(cls.env['ir.module.module'].sudo().search_count([
            ('name', '=', 'lika_so_validation'),
            ('state', '=', 'installed'),
        ]))

    # ------------------------------------------------------------------
    # JSON-RPC plumbing
    # ------------------------------------------------------------------
    def _rpc(self, url, params):
        response = self.url_open(
            url,
            data=json.dumps(self.build_rpc_payload(params)),
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(
            response.status_code, 200,
            "HTTP %s from %s" % (response.status_code, url),
        )
        payload = response.json()
        self.assertNotIn(
            'error', payload,
            "JSON-RPC error from %s: %s" % (url, payload.get('error')),
        )
        return payload['result']

    def _login(self):
        """Authenticate the salesperson through the web stack."""
        self.authenticate(self.sp_login, self.sp_password)
        result = self._rpc('/web/session/authenticate', {
            'db': self.env.cr.dbname,
            'login': self.sp_login,
            'password': self.sp_password,
        })
        self.assertEqual(result['uid'], self.salesperson_id,
                         "session/authenticate returned another user")
        self.assertEqual(result['db'], self.env.cr.dbname)
        self.assertTrue(result.get('user_context'))

    def _call_kw(self, model, method, args, kwargs=None):
        return self._rpc('/web/dataset/call_kw', {
            'model': model,
            'method': method,
            'args': args,
            'kwargs': kwargs or {},
        })

    # ------------------------------------------------------------------
    # Business helpers (all through HTTP)
    # ------------------------------------------------------------------
    def _new_opportunity(self, name='QA E2E HTTP Opportunity', context=None):
        vals = {
            'name': name,
            'type': 'opportunity',
            'company_id': self.company_id,
            'partner_id': self.partner_id,
            'user_id': self.salesperson_id,
            'expected_revenue': 0.0,
        }
        return self._call_kw(
            'crm.lead', 'create', [vals],
            {'context': context} if context else None,
        )

    def _new_order(self, opportunity_id=None, price=100.0, context=None):
        vals = {
            'partner_id': self.partner_id,
            'company_id': self.company_id,
            'user_id': self.salesperson_id,
            'order_line': [(0, 0, {
                'product_id': self.product_id,
                'price_unit': price,
                'tax_ids': [(6, 0, [self.tax_id])],
            })],
        }
        if opportunity_id:
            vals['opportunity_id'] = opportunity_id
        return self._call_kw(
            'sale.order', 'create', [vals],
            {'context': context} if context else None,
        )

    def _read_lead(self, lead_id, names=('expected_revenue', 'message_ids')):
        rows = self._call_kw('crm.lead', 'read', [[lead_id], list(names)])
        self.assertEqual(len(rows), 1, "lead %s not readable" % lead_id)
        return rows[0]

    def _read_order(self, order_id):
        names = ['name', 'state', 'amount_total', 'amount_untaxed',
                 'opportunity_id', 'currency_id']
        rows = self._call_kw('sale.order', 'read', [[order_id], names])
        self.assertEqual(len(rows), 1, "order %s not readable" % order_id)
        return rows[0]

    def _note_bodies(self, lead_id):
        """Plain-text bodies of the note-type chatter messages of a lead."""
        message_ids = self._read_lead(lead_id)['message_ids']
        if not message_ids:
            return []
        rows = self._call_kw(
            'mail.message', 'read', [message_ids, ['body', 'subtype_id']],
        )
        return [
            html2plaintext(row['body'] or '').strip()
            for row in rows
            if row.get('subtype_id') and row['subtype_id'][0] == self.note_subtype_id
        ]

    def _confirm(self, order_id):
        """Confirm while tolerating the optional approval/production gates."""
        if self.has_approval_state:
            # Only sudo() may write approval_state; the bridge then treats the
            # order as approved and lets confirmation through.
            self.env['sale.order'].browse(order_id).sudo().write({
                'approval_state': 'approved',
            })
            self.env.invalidate_all()
        if self.has_so_validation:
            # lika_so_validation requires a Customer PO attachment.
            self.env['ir.attachment'].sudo().create({
                'name': 'PO-qa-e2e.pdf',
                'res_model': 'sale.order',
                'res_id': order_id,
                'raw': b'PO',
            })
        return self._call_kw('sale.order', 'action_confirm', [[order_id]])

    # ------------------------------------------------------------------
    # Scenarios
    # ------------------------------------------------------------------
    def test_qa_e2e_quotation_create_sets_expected_revenue(self):
        """A quotation created over HTTP drives Expected Revenue and chatter."""
        self._login()
        lead_id = self._new_opportunity()
        self.assertEqual(self._read_lead(lead_id)['expected_revenue'], 0.0)

        order_id = self._new_order(lead_id)
        order = self._read_order(order_id)
        # Fixture sanity: 100.00 net with an 11% sale tax gives 111.00 total.
        self.assertAlmostEqual(order['amount_untaxed'], 100.0, places=2)
        self.assertAlmostEqual(order['amount_total'], 111.0, places=2)
        self.assertEqual(order['opportunity_id'][0], lead_id)

        lead = self._read_lead(lead_id)
        self.assertAlmostEqual(lead['expected_revenue'], 111.0, places=2)
        self.assertAlmostEqual(lead['expected_revenue'], order['amount_total'],
                               places=2)

        notes = self._note_bodies(lead_id)
        self.assertTrue(notes, "no chatter note after quotation creation")
        self.assertIn(order['name'], notes[-1])
        self.assertTrue(
            notes[-1].startswith('Expected Revenue updated from quotation'),
            notes[-1],
        )

    def test_qa_e2e_confirm_keeps_amount_total(self):
        """Confirmation keeps the taxed total, not the untaxed subtotal."""
        self._login()
        lead_id = self._new_opportunity(name='QA E2E Confirm Opportunity')
        order_id = self._new_order(lead_id)

        self._confirm(order_id)
        order = self._read_order(order_id)
        self.assertEqual(order['state'], 'sale')
        self.assertAlmostEqual(order['amount_untaxed'], 100.0, places=2)
        self.assertAlmostEqual(order['amount_total'], 111.0, places=2)

        lead = self._read_lead(lead_id)
        self.assertAlmostEqual(lead['expected_revenue'], order['amount_total'],
                               places=2)
        self.assertNotAlmostEqual(lead['expected_revenue'],
                                  order['amount_untaxed'], places=2)

    def test_qa_e2e_no_opportunity_is_a_no_op(self):
        """A quotation without opportunity leaves the control lead untouched."""
        self._login()
        before = self._read_lead(self.control_lead_id)
        notes_before = self._note_bodies(self.control_lead_id)

        order_id = self._new_order(None)
        order = self._read_order(order_id)
        self.assertFalse(order['opportunity_id'])
        self.assertAlmostEqual(order['amount_total'], 111.0, places=2)

        after = self._read_lead(self.control_lead_id)
        self.assertEqual(after['expected_revenue'],
                         before['expected_revenue'])
        self.assertAlmostEqual(after['expected_revenue'], 0.0, places=2)
        self.assertEqual(self._note_bodies(self.control_lead_id),
                         notes_before)

    def test_qa_e2e_note_is_translated_in_id_id(self):
        """The chatter note follows the id_ID context language."""
        self._login()
        id_context = {'lang': 'id_ID'}
        lead_id = self._new_opportunity(
            name='QA E2E Indonesian Opportunity', context=id_context)
        order_id = self._new_order(lead_id, context=id_context)
        order = self._read_order(order_id)

        lead = self._read_lead(lead_id)
        self.assertAlmostEqual(lead['expected_revenue'], order['amount_total'],
                               places=2)
        notes = self._note_bodies(lead_id)
        self.assertTrue(notes, "no chatter note after quotation creation")
        self.assertIn(order['name'], notes[-1])
        self.assertTrue(
            notes[-1].startswith('Pendapatan yang Diharapkan'),
            "id_ID note is not translated: %r" % notes[-1],
        )

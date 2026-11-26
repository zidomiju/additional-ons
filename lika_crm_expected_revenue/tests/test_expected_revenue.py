from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestExpectedRevenue(TransactionCase):
    """Expected Revenue derived from the latest eligible quotation."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company_currency = cls.company.currency_id
        cls.foreign_currency = cls.env['res.currency'].create({
            'name': 'XTS',
            'symbol': 'X',
            'rounding': 0.01,
            'active': True,
        })
        cls.foreign_pricelist = cls.env['product.pricelist'].create({
            'name': 'Expected Revenue Foreign',
            'currency_id': cls.foreign_currency.id,
            'company_id': cls.company.id,
        })
        cls.partner = cls.env['res.partner'].create({
            'name': 'Expected Revenue Customer',
            'company_id': cls.company.id,
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Expected Revenue Service',
            'type': 'service',
            'list_price': 100.0,
        })
        cls.tax_group = cls.env['account.tax.group'].create({
            'name': 'Expected Revenue Taxes',
            'company_id': cls.company.id,
        })
        cls.tax = cls.env['account.tax'].create({
            'name': 'Expected Revenue 10%',
            'amount': 10.0,
            'amount_type': 'percent',
            'type_tax_use': 'sale',
            'company_id': cls.company.id,
            'tax_group_id': cls.tax_group.id,
            'country_id': (cls.company.partner_id.country_id.id
                           or cls.env.ref('base.us').id),
        })
        cls.salesperson = new_test_user(
            cls.env,
            login='er_salesperson',
            name='ER Salesperson',
            groups='base.group_user,sales_team.group_sale_salesman',
            lang='en_US',
        )
        # lika_sequence (installed in the validation database) requires every
        # user that creates a sale order to have initials.
        if 'initials' in cls.env['res.users']._fields:
            cls.env.user.sudo().write({'initials': 'BOT'})
            cls.salesperson.sudo().write({'initials': 'ERS'})

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _create_lead(self, name='Expected Revenue Opportunity', revenue=0.0,
                     user=None):
        user = user or self.env.user
        return self.env['crm.lead'].create({
            'name': name,
            'type': 'opportunity',
            'company_id': self.company.id,
            'partner_id': self.partner.id,
            'user_id': user.id,
            'expected_revenue': revenue,
        })

    def _create_order(self, lead=None, price=100.0, date_order=None,
                      foreign=False, with_tax=True, user=None):
        user = user or self.env.user
        line_vals = {
            'product_id': self.product.id,
            'price_unit': price,
            'tax_ids': [(6, 0, [self.tax.id] if with_tax else [])],
        }
        vals = {
            'partner_id': self.partner.id,
            'user_id': user.id,
            'order_line': [(0, 0, line_vals)],
        }
        if lead is not None:
            vals['opportunity_id'] = lead.id
        if date_order:
            vals['date_order'] = date_order
        if foreign:
            vals['pricelist_id'] = self.foreign_pricelist.id
        return self.env['sale.order'].with_user(user).create(vals)

    def _create_rate(self, rate, day=None, currency=None, company=None):
        return self.env['res.currency.rate'].create({
            'currency_id': (currency or self.foreign_currency).id,
            'company_id': (company or self.company).id,
            'name': day or fields.Date.context_today(self.env.user),
            'rate': rate,
        })

    def _confirm(self, order):
        """Confirm while tolerating the optional approval/production gates."""
        if 'approval_state' in order._fields:
            # Only sudo() may write approval_state; the bridge then treats the
            # order as approved and lets confirmation through.
            order.sudo().write({'approval_state': 'approved'})
        so_validation = self.env['ir.module.module'].sudo().search_count([
            ('name', '=', 'lika_so_validation'),
            ('state', '=', 'installed'),
        ])
        if so_validation:
            # lika_so_validation requires a Customer PO attachment.
            self.env['ir.attachment'].sudo().create({
                'name': 'PO-expected-revenue.pdf',
                'res_model': 'sale.order',
                'res_id': order.id,
                'raw': b'PO',
            })
        return order.action_confirm()

    def _notes(self, lead):
        return lead.sudo().message_ids.filtered(
            lambda m: m.subtype_id == self.env.ref('mail.mt_note'))

    def _assert_expected(self, lead, expected):
        self.assertAlmostEqual(lead.expected_revenue, expected, places=2)

    # ------------------------------------------------------------------
    # Baseline behaviour
    # ------------------------------------------------------------------
    def test_new_quotation_updates_opportunity(self):
        lead = self._create_lead()
        self._assert_expected(lead, 0.0)
        order = self._create_order(lead, price=120.0)
        self._assert_expected(lead, 132.0)
        note = self._notes(lead)
        self.assertTrue(note)
        self.assertIn(order.name, note[-1].body)
        self.assertNotIn('currency rate change', note[-1].body)

    def test_order_line_price_change_updates_opportunity(self):
        lead = self._create_lead()
        order = self._create_order(lead, price=100.0)
        self._assert_expected(lead, 110.0)
        order.order_line.write({'price_unit': 200.0})
        self._assert_expected(lead, 220.0)

    def test_line_create_and_unlink_update_opportunity(self):
        lead = self._create_lead()
        order = self._create_order(lead, price=100.0)
        line = self.env['sale.order.line'].create({
            'order_id': order.id,
            'product_id': self.product.id,
            'price_unit': 50.0,
            'tax_ids': [(6, 0, [self.tax.id])],
        })
        self._assert_expected(lead, 165.0)
        line.unlink()
        self._assert_expected(lead, 110.0)

    def test_older_quotation_change_does_not_override_latest(self):
        lead = self._create_lead()
        older = self._create_order(
            lead, price=100.0, date_order='2026-01-01 10:00:00')
        self._create_order(
            lead, price=300.0, date_order='2026-02-01 10:00:00')
        self._assert_expected(lead, 330.0)
        older.order_line.write({'price_unit': 50.0})
        self._assert_expected(lead, 330.0)

    def test_confirmed_order_is_included(self):
        lead = self._create_lead()
        order = self._create_order(lead, price=100.0)
        self._confirm(order)
        self.assertEqual(order.state, 'sale')
        self._assert_expected(lead, 110.0)

    def test_same_date_tie_breaker_uses_highest_id(self):
        lead = self._create_lead()
        self._create_order(
            lead, price=100.0, date_order='2026-03-01 10:00:00')
        latest = self._create_order(
            lead, price=200.0, date_order='2026-03-01 10:00:00')
        self._assert_expected(lead, 220.0)
        latest.order_line.write({'price_unit': 500.0})
        self._assert_expected(lead, 550.0)

    # ------------------------------------------------------------------
    # Currency conversion
    # ------------------------------------------------------------------
    def test_foreign_currency_uses_current_date_rate(self):
        lead = self._create_lead(revenue=500.0)
        self._create_order(lead, price=100.0, with_tax=False, foreign=True)
        # No rate yet: skip and keep the stored value.
        self._assert_expected(lead, 500.0)
        today = fields.Date.context_today(self.env.user)
        self._create_rate(0.5, day=today)
        self._assert_expected(lead, 200.0)
        # A future rate must not be used for a current-date conversion.
        self._create_rate(0.25, day=today + timedelta(days=1))
        self._assert_expected(lead, 200.0)
        note = self._notes(lead)
        self.assertIn('currency rate change', note[-1].body)

    def test_foreign_currency_rounding(self):
        lead = self._create_lead()
        today = fields.Date.context_today(self.env.user)
        self._create_rate(0.3, day=today)
        self._create_order(lead, price=100.0, with_tax=False, foreign=True)
        # 100 / 0.3 = 333.333... rounded to the company currency.
        self._assert_expected(lead, self.company_currency.round(100.0 / 0.3))

    def test_missing_rate_skips_and_keeps_value(self):
        lead = self._create_lead(revenue=427789000.0)
        self._create_order(lead, price=2.22, with_tax=False, foreign=True)
        self._assert_expected(lead, 427789000.0)
        self.assertFalse(self._notes(lead))

    # ------------------------------------------------------------------
    # Currency rate triggers
    # ------------------------------------------------------------------
    def test_rate_create_triggers_immediate_recompute(self):
        lead = self._create_lead()
        self._create_order(lead, price=100.0, with_tax=False, foreign=True)
        today = fields.Date.context_today(self.env.user)
        self._create_rate(0.5, day=today)
        self._assert_expected(lead, 200.0)

    def test_rate_write_triggers_immediate_recompute(self):
        lead = self._create_lead()
        today = fields.Date.context_today(self.env.user)
        rate = self._create_rate(0.5, day=today)
        self._create_order(lead, price=100.0, with_tax=False, foreign=True)
        self._assert_expected(lead, 200.0)
        rate.write({'rate': 0.25})
        self._assert_expected(lead, 400.0)

    def test_rate_unlink_recomputes_and_skips_without_rate(self):
        lead = self._create_lead()
        today = fields.Date.context_today(self.env.user)
        yesterday = today - timedelta(days=1)
        yesterday_rate = self._create_rate(0.5, day=yesterday)
        today_rate = self._create_rate(0.25, day=today)
        self.assertTrue(yesterday_rate)
        self._create_order(lead, price=100.0, with_tax=False, foreign=True)
        self._assert_expected(lead, 400.0)
        today_rate.unlink()
        # Falls back to yesterday's rate.
        self._assert_expected(lead, 200.0)
        yesterday_rate.unlink()
        # No rate left: skip and keep the last value.
        self._assert_expected(lead, 200.0)

    def test_company_currency_rate_is_a_no_op(self):
        lead = self._create_lead()
        order = self._create_order(lead, price=100.0, with_tax=False)
        self._assert_expected(lead, 100.0)
        self.env['res.currency.rate'].create({
            'currency_id': self.company_currency.id,
            'company_id': self.company.id,
            'name': fields.Date.context_today(self.env.user),
            'rate': 0.5,
        })
        self._assert_expected(lead, 100.0)
        self.assertEqual(order.currency_id, self.company_currency)

    # ------------------------------------------------------------------
    # Fallbacks and opportunity changes
    # ------------------------------------------------------------------
    def test_cancelled_latest_falls_back_to_previous(self):
        lead = self._create_lead()
        self._create_order(
            lead, price=100.0, date_order='2026-01-01 10:00:00')
        latest = self._create_order(
            lead, price=500.0, date_order='2026-02-01 10:00:00')
        self._assert_expected(lead, 550.0)
        latest.action_cancel()
        self.assertEqual(latest.state, 'cancel')
        self._assert_expected(lead, 110.0)

    def test_deleting_latest_falls_back_to_previous(self):
        lead = self._create_lead()
        self._create_order(
            lead, price=100.0, date_order='2026-01-01 10:00:00')
        latest = self._create_order(
            lead, price=500.0, date_order='2026-02-01 10:00:00')
        self._assert_expected(lead, 550.0)
        latest.unlink()
        self._assert_expected(lead, 110.0)

    def test_changing_opportunity_updates_both(self):
        first = self._create_lead(name='First Opportunity')
        second = self._create_lead(name='Second Opportunity')
        self._create_order(
            first, price=100.0, date_order='2026-01-01 10:00:00')
        moving = self._create_order(
            first, price=200.0, date_order='2026-01-02 10:00:00')
        self._create_order(
            second, price=300.0, date_order='2026-01-01 10:00:00')
        self._assert_expected(first, 220.0)
        self._assert_expected(second, 330.0)
        moving.write({
            'opportunity_id': second.id,
            'date_order': '2026-01-03 10:00:00',
        })
        # First fallback to its remaining quotation; second now follows the
        # moved quotation as the latest one.
        self._assert_expected(first, 110.0)
        self._assert_expected(second, 220.0)

    def test_confirm_does_not_regress_to_amount_untaxed(self):
        lead = self._create_lead()
        order = self._create_order(lead, price=100.0)
        self.assertEqual(order.amount_untaxed, 100.0)
        self.assertEqual(order.amount_total, 110.0)
        self._confirm(order)
        self._assert_expected(lead, 110.0)
        self.assertNotAlmostEqual(lead.expected_revenue, order.amount_untaxed)

    # ------------------------------------------------------------------
    # Access and no-op paths
    # ------------------------------------------------------------------
    def test_salesperson_access(self):
        lead = self._create_lead(user=self.salesperson)
        self._create_order(
            lead, price=100.0, user=self.salesperson)
        self._assert_expected(lead, 110.0)
        order = lead.order_ids
        order.with_user(self.salesperson).write({'client_order_ref': 'ER-1'})
        self._assert_expected(lead, 110.0)

    def test_no_opportunity_is_a_no_op(self):
        order = self._create_order(None, price=100.0)
        self.assertFalse(order.opportunity_id)
        self.assertEqual(order.state, 'draft')

    def test_opportunity_without_quotations_is_a_no_op(self):
        lead = self._create_lead(revenue=1000.0)
        lead._recompute_expected_revenue()
        self._assert_expected(lead, 1000.0)
        self.assertFalse(self._notes(lead))

    def test_unchanged_value_posts_no_note(self):
        lead = self._create_lead()
        self._create_order(lead, price=100.0)
        notes = self._notes(lead)
        self.assertEqual(len(notes), 1)
        lead._recompute_expected_revenue()
        self.assertEqual(len(self._notes(lead)), 1)

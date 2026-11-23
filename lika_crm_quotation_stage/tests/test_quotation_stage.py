from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.lika_crm_quotation_stage.models import crm_lead as crm_lead_module

TARGET_NAME = 'Quotation Submit'


@tagged('post_install', '-at_install')
class TestQuotationStage(TransactionCase):
    """Opportunity stage driven by ``sale.order.create``."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))

        cls.partner = cls.env['res.partner'].create({
            'name': 'Quotation Stage Customer',
        })
        cls.other_partner = cls.env['res.partner'].create({
            'name': 'Quotation Stage Other Customer',
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Quotation Stage Service',
            'type': 'service',
            'list_price': 100.0,
        })

        # Reuse the client stage when the database already has it; otherwise
        # create one so the tests do not depend on pre-existing data.
        cls.global_target = cls.env['crm.stage'].search([
            ('name', '=', TARGET_NAME),
            ('team_ids', '=', False),
        ], order='sequence, id', limit=1)
        if not cls.global_target:
            cls.global_target = cls.env['crm.stage'].create({
                'name': TARGET_NAME,
                'sequence': 50,
            })
        base = cls.global_target.sequence

        cls.inquiry_stage = cls.env['crm.stage'].create({
            'name': 'Stage Test Inquiry',
            'sequence': base - 2,
        })
        cls.rfq_stage = cls.env['crm.stage'].create({
            'name': 'Stage Test RFQ',
            'sequence': base - 1,
        })
        cls.ahead_stage = cls.env['crm.stage'].create({
            'name': 'Stage Test Ahead',
            'sequence': base + 1,
        })
        cls.won_stage = cls.env['crm.stage'].create({
            'name': 'Stage Test Won',
            'sequence': base + 2,
            'is_won': True,
        })

        # Team-scoped pipeline: a leading team stage and a team-specific
        # ``Quotation Submit`` that must win over the global stage.
        cls.team = cls.env['crm.team'].create({
            'name': 'Quotation Stage Team',
        })
        cls.team_inquiry_stage = cls.env['crm.stage'].create({
            'name': 'Stage Test Team Inquiry',
            'sequence': base - 10,
            'team_ids': [(6, 0, cls.team.ids)],
        })
        cls.team_target = cls.env['crm.stage'].create({
            'name': TARGET_NAME,
            'sequence': base - 3,
            'team_ids': [(6, 0, cls.team.ids)],
        })

    def _create_lead(self, stage, team=None, **extra):
        values = {
            'name': 'Quotation Stage Opportunity',
            'type': 'opportunity',
            'partner_id': self.partner.id,
            'stage_id': stage.id,
        }
        if team:
            values['team_id'] = team.id
        values.update(extra)
        return self.env['crm.lead'].create(values)

    def _create_quotation(self, lead=None, **extra):
        values = {
            'partner_id': self.partner.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 1,
                'price_unit': self.product.list_price,
            })],
        }
        if lead:
            values['opportunity_id'] = lead.id
        values.update(extra)
        return self.env['sale.order'].create(values)

    def test_inquiry_opportunity_moves_to_quotation_submit(self):
        lead = self._create_lead(self.inquiry_stage)
        self.assertEqual(lead.stage_id, self.inquiry_stage)

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.global_target)

    def test_rfq_formal_opportunity_moves_to_quotation_submit(self):
        lead = self._create_lead(self.rfq_stage)
        self.assertEqual(lead.stage_id, self.rfq_stage)

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.global_target)

    def test_opportunity_already_on_target_is_a_noop(self):
        lead = self._create_lead(self.global_target)
        write_date = lead.write_date

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.global_target)
        self.assertEqual(lead.write_date, write_date)

    def test_won_opportunity_stays_won(self):
        lead = self._create_lead(self.won_stage)
        self.assertTrue(lead.stage_id.is_won)

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.won_stage)

    def test_quotation_without_opportunity_is_a_noop(self):
        order = self._create_quotation()

        self.assertFalse(order.opportunity_id)
        self.assertFalse(self.env['crm.lead'].search([
            ('name', '=', 'Quotation Stage Opportunity'),
        ]))

    def test_missing_target_stage_logs_and_does_nothing(self):
        lead = self._create_lead(self.inquiry_stage)

        self.patch(crm_lead_module, 'TARGET_STAGE_NAME',
                   'Quotation Submit Missing')
        with self.assertLogs(
                'odoo.addons.lika_crm_quotation_stage.models.crm_lead',
                level='WARNING'):
            self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.inquiry_stage)
        self.assertEqual(
            self.env['crm.stage'].search_count([
                ('name', '=', 'Quotation Submit Missing'),
            ]),
            0,
        )

    def test_lookup_uses_english_name_under_indonesian_context(self):
        self.global_target.with_context(lang='id_ID').write({
            'name': 'Proposisi Uji',
        })
        self.assertEqual(
            self.global_target.with_context(lang='id_ID').name,
            'Proposisi Uji')
        self.assertEqual(
            self.global_target.with_context(lang='en_US').name,
            TARGET_NAME)

        lead = self._create_lead(self.inquiry_stage)
        # Creating the quotation in an Indonesian context must still resolve
        # the stage by its English name.
        self.env = self.env(context=dict(self.env.context, lang='id_ID'))
        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.global_target)

    def test_team_stage_wins_and_global_is_the_fallback(self):
        team_lead = self._create_lead(self.team_inquiry_stage, team=self.team)
        global_lead = self._create_lead(self.inquiry_stage)

        self.assertEqual(team_lead._quotation_stage_target(), self.team_target)

        self._create_quotation(team_lead)
        self._create_quotation(global_lead)

        self.assertEqual(team_lead.stage_id, self.team_target)
        self.assertEqual(global_lead.stage_id, self.global_target)

    def test_multiple_quotations_move_only_once(self):
        lead = self._create_lead(self.inquiry_stage)

        self._create_quotation(lead)
        self.assertEqual(lead.stage_id, self.global_target)
        write_date = lead.write_date

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.global_target)
        self.assertEqual(lead.write_date, write_date)

    def test_stage_sequence_guard_keeps_later_stages(self):
        lead = self._create_lead(self.ahead_stage)
        self.assertGreater(lead.stage_id.sequence, self.global_target.sequence)

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.ahead_stage)

    def test_write_opportunity_id_after_create_does_not_move(self):
        lead = self._create_lead(self.inquiry_stage)
        order = self._create_quotation()
        self.assertFalse(order.opportunity_id)

        order.write({'opportunity_id': lead.id})

        self.assertEqual(order.opportunity_id, lead)
        self.assertEqual(lead.stage_id, self.inquiry_stage)

    def test_confirm_does_not_move(self):
        lead = self._create_lead(self.inquiry_stage)
        order = self._create_quotation()
        order.write({'opportunity_id': lead.id})
        self.assertEqual(lead.stage_id, self.inquiry_stage)

        order.action_confirm()

        self.assertEqual(order.state, 'sale')
        self.assertEqual(lead.stage_id, self.inquiry_stage)

    def test_cancel_does_not_move(self):
        lead = self._create_lead(self.inquiry_stage)
        order = self._create_quotation(lead)
        self.assertEqual(lead.stage_id, self.global_target)

        order.action_confirm()
        order.action_cancel()

        self.assertEqual(order.state, 'cancel')
        self.assertEqual(lead.stage_id, self.global_target)

    def test_partial_name_stage_is_not_selected(self):
        decoy = self.env['crm.stage'].create({
            'name': '%s Old' % TARGET_NAME,
            'sequence': self.global_target.sequence - 4,
        })
        lead = self._create_lead(self.inquiry_stage)

        self.assertEqual(lead._quotation_stage_target(), self.global_target)

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.global_target)
        self.assertNotEqual(lead.stage_id, decoy)

    def test_team_target_sequence_between_does_not_move(self):
        between_stage = self.env['crm.stage'].create({
            'name': 'Stage Test Between',
            'sequence': (
                self.team_target.sequence + self.global_target.sequence) // 2,
        })
        self.assertLess(self.team_target.sequence, between_stage.sequence)
        self.assertLess(between_stage.sequence, self.global_target.sequence)
        lead = self._create_lead(between_stage, team=self.team)
        self.assertEqual(lead._quotation_stage_target(), self.team_target)

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, between_stage)

    def test_no_custom_chatter_message(self):
        lead = self._create_lead(self.inquiry_stage)
        messages_before = lead.message_ids

        self._create_quotation(lead)

        self.assertEqual(lead.stage_id, self.global_target)
        self.assertEqual(lead.message_ids, messages_before)

    def test_batch_create_moves_once(self):
        lead = self._create_lead(self.inquiry_stage)
        line = (0, 0, {
            'product_id': self.product.id,
            'product_uom_qty': 1,
            'price_unit': self.product.list_price,
        })

        orders = self.env['sale.order'].create([
            {
                'partner_id': self.partner.id,
                'opportunity_id': lead.id,
                'order_line': [line],
            },
            {
                'partner_id': self.partner.id,
                'opportunity_id': lead.id,
                'order_line': [line],
            },
        ])

        self.assertEqual(len(orders), 2)
        self.assertEqual(orders.opportunity_id, lead)
        self.assertEqual(lead.stage_id, self.global_target)
        # The batch already moved the opportunity; a further application of
        # the rule is a no-op, so the batch produced a single move.
        self.assertFalse(lead._apply_quotation_stage())

    def test_company_mismatch_is_rejected(self):
        company_b = self.env['res.company'].create({
            'name': 'Quotation Stage Second Company',
        })
        lead = self._create_lead(self.inquiry_stage)
        lead.company_id = self.env.company

        with self.assertRaises(UserError) as error:
            self._create_quotation(
                lead,
                company_id=company_b.id,
                team_id=False,
                pricelist_id=False,
            )

        self.assertIn('opportunity_id', str(error.exception))
        self.assertEqual(lead.stage_id, self.inquiry_stage)

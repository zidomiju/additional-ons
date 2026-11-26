import logging

from odoo import fields, models

_logger = logging.getLogger(__name__)

TRIGGER_QUOTATION = 'quotation'
TRIGGER_RATE = 'rate'


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    def _expected_revenue_eligible_order(self):
        """Return the latest linked order that is not cancelled.

        Ordering is ``date_order desc, id desc`` so the most recent date wins
        and the highest id breaks a same-date tie. The search runs with
        ``sudo()`` because sale order record rules can hide other users'
        quotations while a currency rate change must still reach every
        affected opportunity.
        """
        self.ensure_one()
        return self.env['sale.order'].sudo().search([
            ('opportunity_id', '=', self.id),
            ('state', '!=', 'cancel'),
        ], order='date_order desc, id desc', limit=1)

    def _expected_revenue_has_rate(self, currency, company, date):
        """True when a rate on or before ``date`` exists for the currency.

        ``res.currency._convert`` silently falls back to 1:1 when no rate is
        found, so the presence of a rate must be checked explicitly.
        """
        self.ensure_one()
        return bool(self.env['res.currency.rate'].sudo().search_count([
            ('currency_id', '=', currency.id),
            ('company_id', 'in', (False, company.root_id.id)),
            ('name', '<=', date),
        ], limit=1))

    def _expected_revenue_target_amount(self, order=None):
        """Amount of ``order`` in the opportunity company currency.

        Returns ``None`` when the amount cannot be computed. In that case the
        stored value must be left untouched.
        """
        self.ensure_one()
        order = order or self._expected_revenue_eligible_order()
        if not order:
            return None
        company = self.company_id
        target_currency = company.currency_id
        if not target_currency:
            return None
        conversion_date = fields.Date.context_today(self)
        if order.currency_id == target_currency:
            return target_currency.round(order.amount_total)
        if not self._expected_revenue_has_rate(
                order.currency_id, company, conversion_date):
            _logger.info(
                "Expected Revenue skipped for opportunity %s: no %s rate on or "
                "before %s (quotation %s).",
                self.id, order.currency_id.name, conversion_date, order.name,
            )
            return None
        return order.currency_id._convert(
            order.amount_total, target_currency, company, conversion_date)

    def _recompute_expected_revenue(self, trigger=TRIGGER_QUOTATION):
        """Align ``expected_revenue`` with the latest eligible order.

        The value is written only when the rounded value changes; a visible
        chatter note then names the quotation.
        """
        for lead in self:
            order = lead._expected_revenue_eligible_order()
            if not order:
                _logger.info(
                    "Expected Revenue skipped for opportunity %s: no eligible "
                    "quotation.", lead.id,
                )
                continue
            amount = lead._expected_revenue_target_amount(order)
            if amount is None:
                continue
            currency = lead.company_id.currency_id
            current = currency.round(lead.expected_revenue or 0.0)
            if currency.compare_amounts(current, amount) == 0:
                continue
            # The derived write and the chatter note use sudo(): a salesperson
            # may lack write access to a lead, and a currency rate change by an
            # accountant must still update cross-user opportunities.
            lead.sudo().write({'expected_revenue': amount})
            lead._post_expected_revenue_note(order, trigger)

    def _post_expected_revenue_note(self, order, trigger):
        self.ensure_one()
        if trigger == TRIGGER_RATE:
            body = self.env._(
                'Expected Revenue updated from quotation %(order)s after a '
                'currency rate change.',
                order=order.name,
            )
        else:
            body = self.env._(
                'Expected Revenue updated from quotation %(order)s.',
                order=order.name,
            )
        self.sudo().message_post(
            body=body,
            message_type='comment',
            subtype_xmlid='mail.mt_note',
        )

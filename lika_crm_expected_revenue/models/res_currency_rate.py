from odoo import api, models


class ResCurrencyRate(models.Model):
    _inherit = 'res.currency.rate'

    @api.model
    def _recompute_expected_revenue_for_pairs(self, pairs):
        """Recompute opportunities linked to each ``(currency, company)``.

        Pairs are collected before and after a write so that a currency or
        company change refreshes both sides. A rate in the company currency is
        a no-op because no conversion happens.
        """
        Lead = self.env['crm.lead'].sudo()
        seen = set()
        for currency, company in pairs:
            if not currency:
                continue
            key = (currency.id, company.id or 0)
            if key in seen:
                continue
            seen.add(key)
            if company and company.currency_id == currency:
                continue
            domain = [('order_ids.currency_id', '=', currency.id)]
            if company:
                domain.append(('company_id', '=', company.id))
            else:
                # A rate without a company applies to every company; skip the
                # companies whose own currency is the rate currency.
                domain.append(('company_id.currency_id', '!=', currency.id))
            leads = Lead.search(domain)
            if leads:
                leads._recompute_expected_revenue(trigger='rate')

    def _current_currency_company_pairs(self):
        return [(rate.currency_id, rate.company_id) for rate in self]

    @api.model_create_multi
    def create(self, vals_list):
        rates = super().create(vals_list)
        rates.env['res.currency.rate']._recompute_expected_revenue_for_pairs(
            rates._current_currency_company_pairs())
        return rates

    def write(self, vals):
        previous_pairs = self._current_currency_company_pairs()
        res = super().write(vals)
        self._recompute_expected_revenue_for_pairs(
            previous_pairs + self._current_currency_company_pairs())
        return res

    def unlink(self):
        pairs = self._current_currency_company_pairs()
        res = super().unlink()
        # Deleting the last rate makes the conversion impossible; the
        # opportunities are then skipped and keep their stored value.
        self.env['res.currency.rate']._recompute_expected_revenue_for_pairs(pairs)
        return res

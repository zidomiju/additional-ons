from odoo.tests import TransactionCase, new_test_user


class ApprovalTestCommon(TransactionCase):
    """Shared fixtures for the approval engine regression tests.

    Every fixture is created in ``setUpClass`` so the suite never depends on
    the validation data that happens to live in a real database. Rules are the
    one exception: by default every rule is removed inside the transaction so
    selection is deterministic. A class that tests the *seeded* set sets
    ``_unlink_rules = False``.
    """

    _unlink_rules = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context,
            tracking_disable=True,
            mail_create_nolog=True,
        ))
        cls.company = cls.env.ref('base.main_company')
        cls.currency = cls.company.currency_id
        cls.partner = cls.env['res.partner'].sudo().create({
            'name': 'Phase 7 Customer',
            'is_company': True,
        })
        cls.product = cls.env['product.product'].sudo().create({
            'name': 'Phase 7 Product',
            'type': 'consu',
            'sale_ok': True,
            'purchase_ok': True,
        })
        cls.category_a = cls.env.ref(
            'custom_approval_matrix.group_approval_category_a')
        cls.category_b = cls.env.ref(
            'custom_approval_matrix.group_approval_category_b')
        cls.category_c = cls.env.ref(
            'custom_approval_matrix.group_approval_category_c')
        cls.category_d = cls.env.ref(
            'custom_approval_matrix.group_approval_category_d')

        # Rules are global to a model. Remove the database validation rules
        # inside the test transaction so selection is deterministic, unless the
        # class explicitly tests the seeded set.
        if cls._unlink_rules:
            cls.env['custom.approval.matrix.rule'].sudo().search([]).unlink()

        cls.user_a = new_test_user(
            cls.env,
            login='p7_category_a',
            name='P7 Category A',
            groups='base.group_user,custom_approval_matrix.group_approval_category_a',
            initials='PA',
            lang='en_US',
        )
        cls.user_b = new_test_user(
            cls.env,
            login='p7_category_b',
            name='P7 Category B',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_b,'
                'sales_team.group_sale_salesman'
            ),
            initials='PB',
            lang='en_US',
        )
        cls.user_c = new_test_user(
            cls.env,
            login='p7_category_c',
            name='P7 Category C',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_c,'
                'sales_team.group_sale_salesman'
            ),
            initials='PC',
            lang='en_US',
        )
        cls.user_plain = new_test_user(
            cls.env,
            login='p7_plain',
            name='P7 Plain User',
            groups='base.group_user',
            initials='PP',
            lang='en_US',
        )
        cls.user_d = new_test_user(
            cls.env,
            login='p7_category_d',
            name='P7 Category D',
            groups='base.group_user,custom_approval_matrix.group_approval_category_d',
            initials='PD',
            lang='en_US',
        )
        cls.user_ab = new_test_user(
            cls.env,
            login='p7_category_ab',
            name='P7 Category A and B',
            groups=(
                'base.group_user,'
                'custom_approval_matrix.group_approval_category_a,'
                'custom_approval_matrix.group_approval_category_b'
            ),
            initials='PZ',
            lang='en_US',
        )
        cls.user_system = new_test_user(
            cls.env,
            login='p7_plain_system',
            name='P7 System Only',
            groups='base.group_system',
            initials='PS',
            lang='en_US',
        )

    @classmethod
    def _create_rule(cls, model_name, min_amount=0.0, max_amount=0.0,
                     a='none', b='none', c='none', can_create=False,
                     company=None, currency=None, mode=None,
                     d_can_create=None, document_class=None,
                     creator_category=None):
        company = cls.company if company is None else company
        currency = currency or cls.currency
        vals = {
            'name': 'P7 Rule %s' % model_name,
            'model_name': model_name,
            'min_amount': min_amount,
            'max_amount': max_amount,
            'currency_id': currency.id,
            'company_id': company.id if company else False,
            'category_a_action': a,
            'category_b_action': b,
            'category_c_action': c,
            'category_a_can_create': can_create if a != 'none' else False,
            'category_b_can_create': can_create if b != 'none' else False,
            'category_c_can_create': can_create if c != 'none' else False,
            'category_d_can_create': bool(d_can_create),
        }
        # When ``mode``/``document_class``/``creator_category`` are None the
        # product default applies, so a test can assert the shipped default
        # instead of hardcoding it.
        if mode is not None:
            vals['approval_mode'] = mode
        if document_class is not None:
            vals['document_class'] = document_class
        if creator_category is not None:
            vals['creator_category'] = creator_category
        return cls.env['custom.approval.matrix.rule'].sudo().create(vals)

    @classmethod
    def _create_document(cls, amount=100.0, name='P7 Document', creator=None):
        Model = cls.env['custom.approval.document']
        if creator is not None:
            # ``create_uid`` is what the creator routing reads, so the record
            # has to be created as that user; sudo keeps the ACLs out of the way
            # without changing the uid.
            Model = Model.with_user(creator).sudo()
        else:
            Model = Model.sudo()
        return Model.create({
            'name': name,
            'amount_total': amount,
            'currency_id': cls.currency.id,
            'company_id': cls.company.id,
        })

    @classmethod
    def _create_sale_order(cls, amount=100.0, user=None, currency=None,
                           date_order=None, creator=None, project=None,
                           no_tax=False):
        user = user or cls.user_c
        vals = {
            'partner_id': cls.partner.id,
            'company_id': cls.company.id,
            'user_id': user.id,
            'order_line': [(0, 0, {
                'product_id': cls.product.id,
                'product_uom_qty': 1,
                'price_unit': amount,
            })],
        }
        if currency is not None:
            # A sale order derives its currency from the pricelist on create,
            # so an FX order needs a pricelist in that currency rather than a
            # currency written afterwards (which would reprice the lines).
            pricelist = cls.env['product.pricelist'].sudo().search([
                ('currency_id', '=', currency.id),
                ('company_id', 'in', (cls.company.id, False)),
            ], limit=1)
            if not pricelist:
                pricelist = cls.env['product.pricelist'].sudo().create({
                    'name': 'P7 Pricelist %s' % currency.name,
                    'currency_id': currency.id,
                    'company_id': cls.company.id,
                })
            vals['pricelist_id'] = pricelist.id
        if date_order is not None:
            vals['date_order'] = date_order
        if no_tax:
            vals['order_line'][0][2]['tax_ids'] = [(5, 0, 0)]
        Model = cls.env['sale.order']
        if creator is not None:
            Model = Model.with_user(creator).sudo()
        else:
            Model = Model.sudo()
        return Model.create(vals)

    @classmethod
    def _create_purchase_order(cls, amount=100.0, creator=None, project=None,
                               no_tax=False):
        vals = {
            'partner_id': cls.partner.id,
            'company_id': cls.company.id,
            'order_line': [(0, 0, {
                'product_id': cls.product.id,
                'product_qty': 1,
                'price_unit': amount,
                'name': 'Phase 7 item',
                **({'tax_ids': [(5, 0, 0)]} if no_tax else {}),
            })],
        }
        if project is not None and 'project_id' in cls.env['purchase.order']._fields:
            vals['project_id'] = project.id
        Model = cls.env['purchase.order']
        if creator is not None:
            Model = Model.with_user(creator).sudo()
        else:
            Model = Model.sudo()
        return Model.create(vals)

    @classmethod
    def _create_account_fixtures(cls):
        if not hasattr(cls, 'journal') or not cls.journal.exists():
            cls.journal = cls.env['account.journal'].sudo().create({
                'name': 'Phase 7 Journal',
                'type': 'general',
                'code': 'P7J',
                'company_id': cls.company.id,
            })
        if not hasattr(cls, 'account') or not cls.account.exists():
            cls.account = cls.env['account.account'].sudo().create({
                'name': 'Phase 7 Account',
                'code': 'P7ACC',
                'account_type': 'asset_current',
                'company_ids': [(6, 0, [cls.company.id])],
            })

    @classmethod
    def _move_vals(cls, amount=100.0):
        cls._create_account_fixtures()
        return {
            'move_type': 'entry',
            'journal_id': cls.journal.id,
            'company_id': cls.company.id,
            'line_ids': [
                (0, 0, {
                    'account_id': cls.account.id,
                    'name': 'Phase 7 debit',
                    'debit': amount,
                    'credit': 0.0,
                }),
                (0, 0, {
                    'account_id': cls.account.id,
                    'name': 'Phase 7 credit',
                    'debit': 0.0,
                    'credit': amount,
                }),
            ],
        }

    @classmethod
    def _create_invoice(cls, amount=100.0, creator=None,
                        move_type='out_invoice', no_tax=False):
        """Create a customer invoice or vendor bill with one line."""
        from odoo import fields
        cls._create_account_fixtures()
        vals = {
            'move_type': move_type,
            'partner_id': cls.partner.id,
            'company_id': cls.company.id,
            'invoice_date': fields.Date.today(),
            'invoice_line_ids': [(0, 0, {
                'product_id': cls.product.id,
                'quantity': 1,
                'price_unit': amount,
                'name': 'Phase 7 invoice line',
                'account_id': cls.account.id,
                **({'tax_ids': [(5, 0, 0)]} if no_tax else {}),
            })],
        }
        Model = cls.env['account.move']
        if creator is not None:
            Model = Model.with_user(creator).sudo()
        else:
            Model = Model.sudo()
        return Model.create(vals)

    @classmethod
    def _create_move(cls, amount=100.0, creator=None, move_type=None):
        vals = cls._move_vals(amount)
        if move_type is not None:
            vals['move_type'] = move_type
        Model = cls.env['account.move']
        if creator is not None:
            Model = Model.with_user(creator).sudo()
        else:
            Model = Model.sudo()
        return Model.create(vals)

    def _force_approved(self, document):
        """Give ``document`` an approved request and approval state.

        Used by tests that need to start from an already-approved document
        without walking the workflow. The request mirrors what a real submit
        records, so the amount/class re-check sees a genuine approval.
        """
        company = document._get_approval_company()
        request = self.env['custom.approval.request'].sudo().create({
            'name': document.display_name,
            'res_model': document._name,
            'res_id': document.id,
            'amount': document._get_approval_amount(),
            'currency_id': company.currency_id.id,
            'document_class': document._get_approval_document_class(),
            'company_id': company.id,
            'requested_by_id': document.create_uid.id,
            'state': 'approved',
        })
        document.sudo().write({'approval_state': 'approved'})
        return request

    def _submit(self, document, user=None):
        return document.with_user(user or self.user_c).action_submit_for_review()

    def _request_for(self, document):
        return self.env['custom.approval.request'].sudo().search([
            ('res_model', '=', document._name),
            ('res_id', '=', document.id),
        ], order='id desc', limit=1)

    def _activities_for(self, document, user=None):
        activities = document.sudo().activity_ids
        if user:
            activities = activities.filtered(lambda activity: activity.user_id == user)
        return activities

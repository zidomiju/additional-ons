{
    'name': 'Lika Approval Integration',
    'version': '19.0.1.9.0',
    'category': 'Tools',
    'summary': 'Approval matrix bridge for Sale, Purchase and Accounting',
    'description': """
Lika Approval Integration
=========================

Backend bridge between ``custom_approval_matrix`` and the Lika production
modules. It adds the approval mixin to sale orders, purchase orders and
journal entries, and gates their confirmation/posting actions behind the
approval state machine.
""",
    'author': 'Lika Dev',
    'license': 'LGPL-3',
    'depends': [
        'base',
        'mail',
        'sale',
        'purchase',
        'account',
        'crm',
        'stock',
        'custom_approval_matrix',
        'lika_so_validation',
        'sale_blanket_order',
    ],
    'data': [
        'security/ir.model.access.csv',
        'data/approval_matrix_rules.xml',
        'views/sale_order_views.xml',
        'views/purchase_order_views.xml',
        'views/account_move_views.xml',
        'views/stock_picking_views.xml',
        'views/account_payment_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}

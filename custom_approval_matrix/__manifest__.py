{
    'name': 'Custom Approval Matrix',
    'version': '19.0.1.11.0',
    'category': 'Tools',
    'summary': 'Backend approval engine with configurable category rules',
    'description': """
Custom Approval Matrix
======================

Backend approval engine with configurable matrix rules. Any-one approval is
the default: one approval from any eligible category closes the document.
Sequential Category C -> B -> A routing is retained as a legacy mode for rules
that were configured before the mode existed. Also provides amount thresholds,
additive user exceptions, a bounded veto war between categories, audit logging
and one activity per eligible approver. English is the source language;
Indonesian (id_ID) translations ship in the i18n folder.
""",
    'author': 'Lika Dev',
    'license': 'LGPL-3',
    'depends': ['base', 'mail'],
    'data': [
        'security/approval_groups.xml',
        'security/ir.model.access.csv',
        'security/approval_rules.xml',
        'data/approval_activity_type.xml',
        'views/approval_matrix_rule_views.xml',
        'views/approval_user_exception_views.xml',
        'views/approval_reject_wizard_views.xml',
        'views/approval_request_views.xml',
        'views/approval_menu.xml',
    ],
    'post_init_hook': 'activate_indonesian',
    'installable': True,
    'application': True,
    'auto_install': False,
}

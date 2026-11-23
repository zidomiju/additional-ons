{
    'name': 'Lika CRM Quotation Stage',
    'version': '19.0.1.0.0',
    'category': 'Sales/CRM',
    'summary': 'Move the opportunity to Quotation Submit when a quotation is saved',
    'description': """
Lika CRM Quotation Stage
========================

Moves the linked opportunity to the ``Quotation Submit`` stage when a quotation
is created, so the pipeline card does not have to be dragged manually.

The trigger is save-based (``sale.order.create``), not the ``New Quotation``
button. The target stage is resolved by its exact English name with a
``lang='en_US'`` lookup; team-scoped and global stages are searched together
with ``order='sequence, id'`` and ``limit=1``, so the lowest-sequence match
wins. A missing stage is a no-op with a logged warning; the module never
creates a stage and never blocks the quotation.

Won opportunities are never moved backwards and the current stage sequence is
respected, so creating several quotations produces at most one move. No custom
chatter note is posted because CRM stage tracking already records the change.
No backfill is performed: existing opportunities are untouched at install.
""",
    'author': 'Lika Dev',
    'license': 'LGPL-3',
    'depends': [
        'crm',
        'sale_crm',
    ],
    'data': [],
    'installable': True,
    'application': False,
    'auto_install': False,
}

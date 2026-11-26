{
    'name': 'Lika CRM Expected Revenue',
    'version': '19.0.1.0.0',
    'category': 'Sales/CRM',
    'summary': 'Update opportunity expected revenue from linked quotations',
    'description': """
Lika CRM Expected Revenue
=========================

Keeps ``crm.lead.expected_revenue`` aligned with the latest linked quotation.
The value is the latest eligible order total (``amount_total``), including
confirmed orders, converted to the opportunity company currency with the rate
in force on the current date. A visible chatter note records every change.

No backfill is performed: existing values change only when a quotation, an
order line or a currency rate changes.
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

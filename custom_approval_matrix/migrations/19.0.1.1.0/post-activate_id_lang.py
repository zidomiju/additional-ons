"""Activate Indonesian for databases created before the hook existed."""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    from odoo.addons.custom_approval_matrix.hooks import activate_indonesian

    activate_indonesian(env)

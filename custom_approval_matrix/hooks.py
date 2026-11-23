"""Module lifecycle hooks for the approval engine."""


def activate_indonesian(env):
    """Activate ``id_ID`` and load the shipped module translations.

    The language is activated for the database only. No user's preferred
    language is changed; users select Indonesian in their own preferences.
    """
    lang = env['res.lang'].with_context(active_test=False).search([
        ('code', '=', 'id_ID'),
    ], limit=1)
    if not lang:
        return

    installer = env['base.language.install'].sudo().create({
        'lang_ids': [(6, 0, [lang.id])],
        'overwrite': False,
    })
    installer.lang_install()

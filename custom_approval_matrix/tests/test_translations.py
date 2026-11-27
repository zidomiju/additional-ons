from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import ApprovalTestCommon

ENGINE_MODEL = 'custom.approval.document'


@tagged('post_install', '-at_install')
class TestTranslations(ApprovalTestCommon):
    """English source strings with an optional Indonesian translation."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rule = cls._create_rule(
            ENGINE_MODEL, 0.0, 0.0, a='approve', c='review',
            mode='sequential')
        cls.user_id = new_test_user(
            cls.env,
            login='p7_category_c_id',
            name='P7 Category C Indonesian',
            groups='base.group_user,custom_approval_matrix.group_approval_category_c',
            initials='PN',
            lang='en_US',
        )
        cls.user_en = new_test_user(
            cls.env,
            login='p7_category_c_en',
            name='P7 Category C English',
            groups='base.group_user,custom_approval_matrix.group_approval_category_c',
            initials='PE',
            lang='en_US',
        )

    def test_indonesian_is_active_and_english_remains_default(self):
        lang = self.env['res.lang'].with_context(active_test=False).search([
            ('code', '=', 'id_ID'),
        ], limit=1)
        self.assertTrue(lang)
        self.assertTrue(lang.active)
        self.assertEqual(self.env.ref('base.user_admin').lang, 'en_US')

    def test_user_error_is_translated(self):
        document = self._create_document()

        with self.assertRaises(UserError) as indonesian:
            document.with_context(lang='id_ID').action_review()
        self.assertEqual(
            str(indonesian.exception),
            "Hanya dokumen yang menunggu tinjauan yang dapat ditinjau.",
        )

        with self.assertRaises(UserError) as english:
            document.with_context(lang='en_US').action_review()
        self.assertEqual(
            str(english.exception),
            "Only documents pending review can be reviewed.",
        )

    def test_field_label_and_selection_are_translated(self):
        Model = self.env['custom.approval.document']

        indonesian = Model.with_context(lang='id_ID').fields_get(
            ['approval_state'])['approval_state']
        self.assertEqual(indonesian['string'], 'Status Persetujuan')
        self.assertIn(('draft', 'Draf'), indonesian['selection'])

        english = Model.with_context(lang='en_US').fields_get(
            ['approval_state'])['approval_state']
        self.assertEqual(english['string'], 'Approval State')
        self.assertIn(('draft', 'Draft'), english['selection'])

    def test_activity_summary_uses_recipient_language(self):
        self.user_id.lang = 'id_ID'
        document = self._create_document()

        document.with_user(self.user_id).action_submit_for_review()

        indonesian_activity = self._activities_for(document, self.user_id)
        english_activity = self._activities_for(document, self.user_en)
        self.assertEqual(len(indonesian_activity), 1)
        self.assertEqual(len(english_activity), 1)
        self.assertEqual(indonesian_activity.summary, 'Persetujuan Diperlukan')
        self.assertEqual(english_activity.summary, 'Approval Required')

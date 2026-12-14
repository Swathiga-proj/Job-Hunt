import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from app import apply_browser


class BrowserFillTests(unittest.TestCase):
    def test_only_empty_contact_fields_filled_and_resume_uploaded(self):
        scope = Mock()
        fields = scope.get_by_label.return_value
        fields.count.return_value = 1
        fields.first.is_visible.return_value = True
        fields.first.is_editable.return_value = True
        fields.first.input_value.return_value = ''
        files = scope.locator.return_value
        files.count.return_value = 1
        files.nth.return_value.evaluate.return_value = 'Resume resume'
        result = apply_browser.fill_form(scope, {'email': 'test@example.com'}, Path('/tmp/resume.pdf'))
        self.assertEqual(result, ['email', 'resume upload'])
        fields.first.fill.assert_called_once_with('test@example.com')
        files.nth.return_value.set_input_files.assert_called_once_with('/tmp/resume.pdf')
        scope.get_by_role.assert_not_called()
        scope.click.assert_not_called()

    def test_cover_letter_upload_not_used(self):
        scope = Mock()
        files = scope.locator.return_value
        files.count.return_value = 1
        files.nth.return_value.evaluate.return_value = 'Cover Letter'
        self.assertEqual(apply_browser.fill_form(scope, {}, Path('/tmp/resume.pdf')), [])
        files.nth.return_value.set_input_files.assert_not_called()

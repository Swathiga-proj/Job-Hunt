import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import matcher, sources


class FullJobDescriptionTests(unittest.TestCase):
    def test_full_description_survives_storage_and_model_prompts(self):
        description = 'Python backend experience. ' * 800 + 'FINAL REQUIREMENT: India eligible.'
        listing = sources._job('test', 'Engineer', 'Example', 'Remote',
                               'https://example.com/job', description, '2026-10-20')
        self.assertEqual(listing['description'], description)
        job = SimpleNamespace(**listing)
        model = Mock()
        model.generate_content.return_value.text = 'Cover letter'
        result = {'score': 80, 'should_apply': True,
                  'location_fit': 'global_remote', 'timezone_fit': 'possible_async'}
        with patch.object(matcher, '_wait_for_slot'), \
             patch.object(matcher, '_model', return_value=model), \
             patch.object(matcher, '_fn_args', return_value=result):
            matcher.score(job)
            self.assertIn(description, model.generate_content.call_args.args[0])
            matcher.draft_cover_letter(job)
            self.assertIn(description, model.generate_content.call_args.args[0])


if __name__ == '__main__':
    unittest.main()

import unittest
from unittest.mock import Mock, patch
from app import pipeline


class RoleFilterTests(unittest.TestCase):
    profile = {'target_roles': ['Python Backend Engineer', 'AI Engineer / RAG Engineer'],
               'exclude_title_keywords': ['manager', 'intern']}

    def test_matching_role_families(self):
        for title in ['Senior Python Developer', 'Backend Engineer', 'Back-End Developer',
                      'AI Engineer', 'RAG Developer', 'Machine Learning Engineer', 'LLM Engineer']:
            self.assertTrue(pipeline._target_role_ok(title, self.profile), title)

    def test_unrelated_titles_and_substrings_rejected(self):
        for title in ['CFO & Business Advisor | $182K+ OTE | Remote', 'Graphic Designer',
                      'Training Specialist', 'Payroll Engineer', 'iOS Developer', 'AI Product Manager']:
            self.assertFalse(pipeline._target_role_ok(title, self.profile), title)

    def test_ios_only_when_targeted(self):
        self.assertTrue(pipeline._target_role_ok('Senior iOS Developer', {'target_roles': ['iOS Developer']}))

    def test_unrelated_job_never_calls_scorer(self):
        session = Mock()
        job = Mock(title='CFO & Business Advisor', status='new')
        session.query.return_value.filter.return_value.order_by.return_value.all.return_value = [job]
        with patch.object(pipeline, 'init_db'), \
             patch.object(pipeline.sources, 'fetch_all', return_value=[]), \
             patch.object(pipeline, 'Session') as factory, \
             patch.object(pipeline.matcher, 'score') as score, \
             patch.object(pipeline.notify, 'send_digest'), \
             patch.object(pipeline.config, 'PROFILE', self.profile):
            factory.return_value.__enter__.return_value = session
            pipeline.run()
            score.assert_not_called()
            self.assertEqual(job.status, 'skipped')
            self.assertIsNone(job.score)

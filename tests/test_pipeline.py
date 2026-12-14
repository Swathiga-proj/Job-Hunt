import unittest
from unittest.mock import Mock, patch
from google.api_core.exceptions import NotFound
from app import pipeline


class PipelineFailureTests(unittest.TestCase):
    def run_with_error(self, error):
        session = Mock()
        session.query.return_value.filter.return_value.order_by.return_value.all.return_value = [Mock(title='Python Backend Engineer', location='Remote', description='Python role')]
        with patch.object(pipeline, 'init_db'), \
             patch.object(pipeline.sources, 'fetch_all', return_value=[]), \
             patch.object(pipeline, 'Session') as factory, \
             patch.object(pipeline.matcher, 'score', side_effect=error), \
             patch.object(pipeline.notify, 'send_digest') as digest:
            factory.return_value.__enter__.return_value = session
            if isinstance(error, NotFound):
                with self.assertRaisesRegex(RuntimeError, 'Scoring unavailable'):
                    pipeline.run()
                digest.assert_not_called()
            else:
                with self.assertLogs('pipeline', level='ERROR'):
                    pipeline.run()
                digest.assert_called_once_with([], 0)

    def test_missing_model_stops_run(self):
        self.run_with_error(NotFound('model retired'))

    def test_failed_scoring_not_counted_as_scored(self):
        self.run_with_error(ValueError('invalid model response'))

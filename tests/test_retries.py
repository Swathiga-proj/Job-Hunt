import unittest
from unittest.mock import Mock, patch
from google.api_core.exceptions import ServiceUnavailable, NotFound, ResourceExhausted
from app import matcher, pipeline


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.pacing = patch.object(matcher, '_wait_for_slot')
        self.pacing.start()
        self.addCleanup(self.pacing.stop)
        self.jitter = patch.object(matcher.random, 'uniform', return_value=0)
        self.jitter.start()
        self.addCleanup(self.jitter.stop)

    @patch.object(matcher.time, 'sleep')
    def test_transient_failure_then_success(self, sleep):
        model = Mock()
        model.generate_content.side_effect = [ServiceUnavailable('busy'), 'ok']
        self.assertEqual(matcher._generate(model, 'prompt'), 'ok')
        self.assertEqual(model.generate_content.call_count, 2)
        sleep.assert_called_once_with(30)

    @patch.object(matcher.time, 'sleep')
    def test_retries_are_bounded(self, sleep):
        model = Mock()
        model.generate_content.side_effect = ServiceUnavailable('busy')
        with self.assertRaises(ServiceUnavailable):
            matcher._generate(model, 'prompt')
        self.assertEqual(model.generate_content.call_count, 4)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [30, 60, 120])

    @patch.object(matcher.time, 'sleep')
    def test_missing_model_not_retried(self, sleep):
        model = Mock()
        model.generate_content.side_effect = NotFound('retired')
        with self.assertRaises(NotFound):
            matcher._generate(model, 'prompt')
        sleep.assert_not_called()

    def test_outage_stops_queue_without_false_success_digest(self):
        session = Mock()
        jobs = [Mock(status='new', title='Python Backend Engineer', location='Remote', description='Python role'), Mock(status='new', title='Python Backend Engineer', location='Remote', description='Python role')]
        session.query.return_value.filter.return_value.order_by.return_value.all.return_value = jobs
        with patch.object(pipeline, 'init_db'), \
             patch.object(pipeline.sources, 'fetch_all', return_value=[]), \
             patch.object(pipeline, 'Session') as factory, \
             patch.object(matcher, 'score', side_effect=ServiceUnavailable('busy')) as score, \
             patch.object(pipeline.notify, 'send_digest') as digest:
            factory.return_value.__enter__.return_value = session
            with self.assertRaisesRegex(RuntimeError, 'unscored jobs remain queued'):
                pipeline.run()
            self.assertEqual(score.call_count, 1)
            self.assertEqual([j.status for j in jobs], ['new', 'new'])
            digest.assert_not_called()


class QuotaTests(unittest.TestCase):
    @patch.object(matcher.time, 'sleep')
    @patch.object(matcher, '_wait_for_slot')
    def test_daily_quota_is_not_retried(self, pace, sleep):
        model = Mock()
        model.generate_content.side_effect = ResourceExhausted('quota GenerateRequestsPerDay exhausted')
        with self.assertRaises(ResourceExhausted):
            matcher._generate(model, 'prompt')
        self.assertEqual(model.generate_content.call_count, 1)
        sleep.assert_not_called()

    @patch.object(matcher.time, 'sleep')
    @patch.object(matcher, '_wait_for_slot')
    @patch.object(matcher.random, 'uniform', return_value=0)
    def test_server_wait_is_respected(self, jitter, pace, sleep):
        response = Mock(headers={'Retry-After': '90'})
        response.json.return_value = {'error': {'details': [{'retryDelay': '95s'}]}}
        model = Mock()
        model.generate_content.side_effect = [ResourceExhausted('slow down', response=response), 'ok']
        self.assertEqual(matcher._generate(model, 'prompt'), 'ok')
        sleep.assert_called_once_with(95)

    @patch.object(matcher.time, 'sleep')
    @patch.object(matcher, '_wait_for_slot')
    def test_long_server_wait_defers_without_retrying_early(self, pace, sleep):
        response = Mock(headers={'Retry-After': '3600'})
        response.json.return_value = {}
        model = Mock()
        model.generate_content.side_effect = ResourceExhausted('slow down', response=response)
        with self.assertRaises(ResourceExhausted):
            matcher._generate(model, 'prompt')
        self.assertEqual(model.generate_content.call_count, 1)
        sleep.assert_not_called()

    @patch.object(matcher.time, 'monotonic', side_effect=[100, 100, 101, 115])
    @patch.object(matcher.time, 'sleep')
    @patch.object(matcher, '_next_request_at', 0)
    def test_request_gap_applies_to_consecutive_calls(self, sleep, clock):
        matcher._wait_for_slot()
        matcher._wait_for_slot()
        sleep.assert_called_once_with(14)

import unittest
from unittest.mock import Mock, patch
from google.api_core.exceptions import ResourceExhausted
from app import matcher, config


class GeminiHTTPSTests(unittest.TestCase):
    @patch.object(matcher.httpx, 'post')
    def test_serializes_full_prompt_and_parses_function_call(self, post):
        post.return_value.is_success = True
        post.return_value.json.return_value = {'candidates': [{'content': {'role': 'model', 'parts': [
            {'functionCall': {'name': 'score_job', 'args': {'score': 20, 'should_apply': False}}}
        ]}}]}
        prompt = 'Full JD ' * 3000 + 'LAST REQUIREMENT'
        model = matcher._model(config.MATCH_MODEL, tools=[matcher.SCORE_FN], system='Screen jobs')
        result = model.generate_content(prompt, tool_config={'function_calling_config': {'mode': 'ANY'}})
        self.assertEqual(matcher._fn_args(result)['score'], 20)
        body = post.call_args.kwargs['json']
        self.assertEqual(body['contents'][0]['parts'][0]['text'], prompt)
        self.assertIn('functionDeclarations', body['tools'][0])
        self.assertNotIn('$alt', post.call_args.args[0])
        self.assertEqual(post.call_args.kwargs['timeout'], config.GEMINI_REQUEST_TIMEOUT_SECONDS)

    @patch.object(matcher.httpx, 'post')
    def test_quota_error_retains_retry_metadata(self, post):
        response = Mock(is_success=False, status_code=429, headers={'Retry-After': '90'})
        response.json.return_value = {'error': {'message': 'slow down', 'details': [{'retryDelay': '95s'}]}}
        post.return_value = response
        with self.assertRaises(ResourceExhausted) as caught:
            matcher._model(config.MATCH_MODEL).generate_content('test')
        self.assertEqual(matcher._quota_advice(caught.exception), (False, 95))

import datetime as dt
import unittest
from unittest.mock import patch
from app import sources


class SourceTests(unittest.TestCase):
    def test_feed_dates_normalized_to_utc(self):
        expected = dt.datetime(2026, 10, 19, 9, 21, 57)
        for value in ['Mon, 19 Oct 2026 09:21:57 +0000',
                      '2026-10-19T14:51:57+05:30', '2026-10-19T09:21:57Z',
                      expected.replace(tzinfo=dt.timezone.utc), 1792401717,
                      1792401717000]:
            self.assertEqual(sources._parse_dt(value), expected)
        self.assertIsNone(sources._parse_dt('invalid'))

    @patch.object(sources.httpx, 'get')
    def test_jobgether_dictionary_results(self, get):
        get.return_value.json.return_value = {'jobs': [{
            'title': 'Python Developer', 'company': 'Example', 'url': 'https://example.com/job',
            'postedAt': '2026-10-19T09:21:57Z'}]}
        jobs = sources.jobgether({'remote_queries': ['python']})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]['posted_at'], dt.datetime(2026, 10, 19, 9, 21, 57))

    @patch.object(sources.httpx, 'get')
    def test_wwr_rss_title_and_date(self, get):
        get.return_value.content = b'''<rss version="2.0"><channel><item>
        <title>Example: Python Developer</title><author>Example</author>
        <link>https://example.com/job</link><pubDate>Mon, 19 Oct 2026 09:21:57 +0000</pubDate>
        </item></channel></rss>'''
        jobs = sources.weworkremotely({'title_keywords': ['python']})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]['title'], 'Python Developer')
        self.assertIsNone(jobs[0]['posted_at'].tzinfo)

    def test_invalid_listing_does_not_stop_other_sources(self):
        now = dt.datetime.now(dt.timezone.utc)
        def sample(profile):
            return [sources._job('test', 'Python', 'Bad', 'Remote', 'https://bad', '', 'bad'),
                    sources._job('test', 'Python', 'Good', 'Remote', 'https://good', '', now)]
        with patch.object(sources, 'SOURCES', [sample]):
            jobs = sources.fetch_all({})
        self.assertEqual([j['company'] for j in jobs], ['Good'])

    @patch.object(sources.httpx, 'get')
    def test_himalayas_page_pagination(self, get):
        get.return_value.json.return_value = {'jobs': [{'pubDate': 1792401717}], 'limit': 20, 'totalCount': 45}
        jobs = sources.himalayas({'remote_queries': ['python']})
        self.assertEqual(jobs[0]['posted_at'], dt.datetime(2026, 10, 19, 9, 21, 57))
        self.assertEqual([call.kwargs['params']['page'] for call in get.call_args_list], [1, 2, 3])
        self.assertEqual(get.call_args.kwargs['params']['search'], 'python')


if __name__ == '__main__':
    unittest.main()

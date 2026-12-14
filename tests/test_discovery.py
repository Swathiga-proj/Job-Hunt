import unittest
from unittest.mock import patch
from types import SimpleNamespace
from app import discover


def page(url, html, status=200):
    return SimpleNamespace(url=url, text=html, status_code=status)


class DiscoveryTests(unittest.TestCase):
    @patch.object(discover, '_get')
    def test_follows_external_careers_link_before_guessing(self, get):
        get.side_effect = [page('https://example.com/', '<footer><a href="https://jobs.ashbyhq.com/example">Careers</a></footer>'),
                           page('https://jobs.ashbyhq.com/example', '<h1>Open positions</h1>')]
        self.assertEqual(discover._probe_website('example.com'), 'https://jobs.ashbyhq.com/example')
        self.assertEqual(get.call_count, 2)

    @patch.object(discover, '_get')
    def test_follows_relative_accessibility_label(self, get):
        get.side_effect = [page('https://example.com/', '<a href="/team/opportunities" aria-label="Join our team">Go</a>'),
                           page('https://example.com/team/opportunities', '<h1>Careers</h1>')]
        self.assertEqual(discover._probe_website('example.com'), 'https://example.com/team/opportunities')

    @patch.object(discover, '_get')
    def test_tries_careers_path_if_no_navigation_link(self, get):
        get.side_effect = [page('https://example.com/', '<h1>Example</h1>'),
                           page('https://example.com/careers', '<h1>Careers</h1>')]
        self.assertEqual(discover._probe_website('example.com'), 'https://example.com/careers')

    def test_home_redirect_and_soft_404_rejected(self):
        self.assertFalse(discover._career_page(page('https://example.com/', 'Careers'), 'https://example.com'))
        self.assertFalse(discover._career_page(page('https://example.com/careers', '<h1>404 Not found</h1><footer>Careers</footer>')))

    @patch.object(discover, '_probe_ats')
    @patch.object(discover, '_probe_website', return_value='https://example.com/careers')
    def test_website_precedes_ats_guesses(self, website, ats):
        hit = discover.find('Example', 'example.com')
        self.assertEqual(hit['via'], 'website')
        ats.assert_not_called()

    @patch.object(discover, '_probe_ats')
    @patch.object(discover, '_search_ddg', return_value='https://example.com/careers')
    def test_name_only_search_precedes_ats_guesses(self, search, ats):
        self.assertEqual(discover.find('Example')['careers_url'], 'https://example.com/careers')
        ats.assert_not_called()

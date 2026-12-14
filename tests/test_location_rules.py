import unittest
from app import sources,pipeline


class IndiaLocationTests(unittest.TestCase):
    def test_foreign_locations_rejected_even_with_remote(self):
        for location in ['Remote in Europe', 'Europe (Remote)', 'Germany', 'Remote - Paris, France',
                         'Canada - Remote', 'Remote, Singapore', 'London, UK', 'Remote - Brazil']:
            self.assertFalse(sources.location_ok({'location':location}), location)

    def test_india_worldwide_and_unspecified_remote(self):
        for location in ['India', 'Remote - India', 'Bengaluru', 'Worldwide', 'Global Remote',
                         'Remote worldwide', 'Anywhere', 'Work from any country', 'Remote', '']:
            self.assertTrue(sources.location_ok({'location':location}), location)

    def test_jd_restrictions_override_worldwide_claims(self):
        for description in ['Global remote team. Must be based in Germany.',
                            'Work anywhere in Europe.', 'Candidates based in Canada only.',
                            'Worldwide except India.']:
            self.assertFalse(sources.location_ok({'location':'Remote', 'description':description}),description)

    def test_full_description_checked(self):
        self.assertFalse(sources.location_ok({'location':'Remote','description':'About us. '*1000+'Must reside in France.'}))

    def test_eu_match_not_accepted(self):
        self.assertFalse(pipeline._is_match({'score':95,'should_apply':True,
                                            'location_fit':'eu_remote','timezone_fit':'good_for_ist'}))

import unittest
from aurora_transcript_navigation import preview_navigation
from aurora_transcript_navigation_panel import readable_navigation
from test_aurora_transcript_navigation import draft
from test_aurora_transcript_catalog import catalog


class NavigationViewsTests(unittest.TestCase):
    def test_readable_chapter_has_exact_handles_and_no_verification_claim(self):
        card=preview_navigation(catalog(),draft())['hits'][0];text=readable_navigation(card)
        for expected in ('Capture repair','chapter-1','segment-a','10–20','partial','Source bytes not checked','Metadata created:','Segment-wide dates'):
            self.assertIn(expected,text)

    def test_collection_missing_member_and_backlinks_are_explicit(self):
        card=preview_navigation(catalog(),draft(),kind='collections',segment_id='segment-a')['hits'][0]
        text=readable_navigation(card)
        for expected in ('missing-chapter','Chapter missing from this revision','unknown','same segment','Backlinks: 2'):
            self.assertIn(expected,text)

    def test_empty_and_error_states_are_readable(self):
        self.assertIn('Load current',readable_navigation({}))
        self.assertEqual(readable_navigation({'error':'Catalogue changed'}),'Catalogue changed')
        self.assertEqual(readable_navigation({'status':'empty','scope':'No current navigation pointer'}),'No current navigation pointer')


if __name__=='__main__':unittest.main()

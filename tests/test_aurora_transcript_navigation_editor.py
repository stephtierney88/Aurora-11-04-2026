import json
import unittest
from aurora_transcript_navigation_editor import parse_draft,readable_publication


class NavigationEditorTests(unittest.TestCase):
    def test_identity_size_schema_and_json_fail_closed(self):
        draft=dict(version=1,conversation_id='fixture',chapters=[],collections=[])
        self.assertEqual(parse_draft(json.dumps(draft),'fixture'),draft)
        for text,cid in ((json.dumps(draft),'other'),('{bad','fixture'),('x'*(128*1024+1),'fixture'),
                         (json.dumps(dict(draft,body='not metadata')),'fixture')):
            with self.assertRaises(ValueError):parse_draft(text,cid)

    def test_readable_preserves_unknown_and_uncertain_evidence(self):
        text=readable_publication(dict(status='uncertain',edit_id='a'*32,current_matches='after',replay_allowed=False))
        self.assertIn('UNCERTAIN',text);self.assertIn('a'*32,text);self.assertIn('missing receipt',text)
        self.assertNotIn('applied',text)
        self.assertIn('Duplicate request: True',readable_publication(dict(status='applied',duplicate=True)))

    def test_preview_includes_full_versions_and_noop(self):
        text=readable_publication(dict(status='preview',request_hash='b'*64,changed=False,
            request=dict(catalog_version='c'*64,parent_version=None,parent_revision_id=None),counts=dict(chapter_count=1)))
        self.assertIn('b'*64,text);self.assertIn('c'*64,text);self.assertIn('no-op',text);self.assertIn('none',text)


if __name__=='__main__':unittest.main()

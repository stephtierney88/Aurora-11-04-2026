import unittest
from aurora_transcript_storage_inspection import inspection_availability
from aurora_transcript_storage_panel import readable_storage


class StorageViewTests(unittest.TestCase):
    def test_inventory_never_claims_verified_or_failed_receipt(self):
        entry=dict(name='example.intent.json',family='navigation_edit',entry_type='file',bytes=10,modified_at=None,
            attention=['receipt_not_present'],conversation_scope='unknown_without_content_inspection',
            counterpart=dict(name='example.receipt.json',presence='not_present_at_inventory'),next_step='Inspect exact ID.')
        text=readable_storage(dict(status='inventory_item',entry=entry,catalog_version='c'*64,inventory_version='d'*64))
        self.assertIn('File present — not verified',text);self.assertIn('receipt verification',text)
        self.assertIn('unknown',text);self.assertIn('c'*64,text);self.assertIn('d'*64,text)
        self.assertNotIn('Applied',text)

    def test_uncertain_read_completion_remains_visible(self):
        text=readable_storage(dict(status='inspected',authority='NavigationStore.status',publication_status='uncertain',
            verification_scope='metadata',event_bodies_read=False,event_bodies_returned=False,omitted_fields=['draft'],
            evidence=dict(edit_id='a'*32,current_matches='after')))
        self.assertIn('UNCERTAIN',text);self.assertIn('a'*32,text);self.assertIn('after',text);self.assertIn('Omitted fields: draft',text)
        self.assertIn('Event bodies returned: no',text)

    def test_shared_availability_preserves_unknown_and_foreign(self):
        card=dict(entry_type='file',conversation_scope='unknown_without_content_inspection',family='navigation_edit')
        self.assertEqual(inspection_availability(card)['status'],'supported')
        self.assertEqual(inspection_availability(dict(card,entry_type='missing'))['status'],'unavailable')
        self.assertEqual(inspection_availability(dict(card,conversation_scope='other_named_conversation'))['status'],'foreign_selection')
        for family in ('staging','unrecognized','guard','segment_plain'):
            self.assertEqual(inspection_availability(dict(card,family=family))['status'],'unsupported_inspection')
        self.assertEqual(inspection_availability(dict(card,family='segment_gzip',catalogue_relation='declared_by_selected_catalogue'))['status'],'supported')

    def test_errors_and_empty_state_give_explicit_next_action(self):
        self.assertIn('Load inventory',readable_storage({}))
        self.assertIn('Reload inventory explicitly',readable_storage(dict(status='error',error='stale')))


if __name__=='__main__':unittest.main()

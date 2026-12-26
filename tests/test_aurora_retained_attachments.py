"""Exact explicit attachments share the opt-in retained context transition boundary."""
import copy
import json
import unittest

from aurora_navigation_context import with_retained_attachments, responses_navigation_identity, format_navigation
from aurora_responses_reasoning import ResponsesReasoningSession, ResponsesReasoningError
from aurora_context_accounting import inspect_payload, source_manifest
from test_aurora_responses_reasoning import payload, completed

POLICY='fresh_chain_on_change'


class RetainedAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.audit=dict(mode='off',status='off',responses_policy=POLICY)
        self.messages=[dict(role='user',content='Explicit pinned source: title\nPRIVATE_EXCERPT')]
        self.sources=[dict(source_id='a'*32,digest='b'*64,destination='pinned',attachment_text_digest='c'*64)]

    def identity(self,messages=None,sources=None,audit=None):
        return responses_navigation_identity(with_retained_attachments(audit or self.audit,
            self.messages if messages is None else messages,self.sources if sources is None else sources))

    def prepare(self,session,messages,sources,card=False):
        audit=dict(self.audit,mode='selected',status='prepared',configuration_sha256='d'*64,text_sha256='e'*64) if card else self.audit
        body=payload();body['messages']=[dict(role='system',content='Init'),*messages,dict(role='user',content='CURRENT')]
        if card:body['messages'].insert(1,dict(role='user',content='CARD'))
        return session.prepare(body,base_effort='low',current_messages=[dict(role='user',content='CURRENT')],
            navigation_identity=self.identity(messages,sources,audit),navigation_policy=POLICY)

    def test_off_empty_and_legacy_keep_original_identity(self):
        self.assertEqual(self.identity([],[]),'')
        legacy=dict(self.audit,responses_policy='reject')
        self.assertEqual(with_retained_attachments(legacy,self.messages,self.sources),legacy)
        self.assertEqual(responses_navigation_identity(legacy),'')
        card=dict(self.audit,mode='selected',status='prepared',configuration_sha256='d'*64,text_sha256='e'*64)
        self.assertEqual(self.identity([],[],card),responses_navigation_identity(card))

    def test_exact_messages_source_identity_and_order_are_bound(self):
        original=self.identity()
        self.assertEqual(original,self.identity(copy.deepcopy(self.messages),copy.deepcopy(self.sources)))
        for changed in (dict(self.messages[0],role='system'),dict(self.messages[0],content='Renamed\nPRIVATE_EXCERPT'),
                        dict(self.messages[0],content='Different excerpt')):
            with self.subTest(message=changed):self.assertNotEqual(original,self.identity([changed]))
        for key,value in (('source_id','f'*32),('digest','f'*64),('destination','handoff'),('attachment_text_digest','f'*64)):
            with self.subTest(key=key):self.assertNotEqual(original,self.identity(sources=[dict(self.sources[0],**{key:value})]))
        second=dict(role='system',content='Second source')
        second_source=dict(self.sources[0],source_id='f'*32)
        self.assertNotEqual(self.identity(self.messages+[second],self.sources+[second_source]),
                            self.identity([second]+self.messages,[second_source]+self.sources))

    def test_audit_is_detached_metadata_only_and_explains_inheritance(self):
        before=copy.deepcopy((self.audit,self.messages,self.sources))
        audit=with_retained_attachments(self.audit,self.messages,self.sources)
        self.assertEqual((self.audit,self.messages,self.sources),before)
        self.assertNotIn('PRIVATE_EXCERPT',json.dumps(audit));self.assertNotIn('title',json.dumps(audit))
        self.assertEqual(audit['retained_attachments']['count'],1)
        self.assertIn('inherited once',format_navigation(audit))

    def test_malformed_or_unqualified_identity_rejects(self):
        with self.assertRaises(ValueError):with_retained_attachments(self.audit,self.messages,[])
        for evidence in (dict(count=True,identity='a'*64),dict(count=0,identity='a'*64),
                         dict(count=1,identity=''),dict(count=1,identity='guess'),dict(count=-1,identity='')):
            with self.subTest(evidence=evidence),self.assertRaises(ValueError):
                responses_navigation_identity(dict(self.audit,retained_attachments=evidence))
        with self.assertRaises(ValueError):responses_navigation_identity(dict(self.audit,responses_policy='reject',
            retained_attachments=dict(count=1,identity='a'*64)))

    def test_initial_linked_replacement_removal_preserve_exact_effective_context(self):
        session=ResponsesReasoningSession()
        first=self.prepare(session,self.messages,self.sources);session.complete(first,completed(1))
        self.assertIn('PRIVATE_EXCERPT',str(first.payload))
        second=self.prepare(session,self.messages,self.sources);session.complete(second,completed(2))
        self.assertEqual(second.payload['previous_response_id'],'resp_1');self.assertNotIn('PRIVATE_EXCERPT',str(second.payload))
        revised=[dict(role='user',content='Explicit pinned source: NEW')]
        third=self.prepare(session,revised,self.sources);session.complete(third,completed(3))
        self.assertNotIn('previous_response_id',third.payload);self.assertNotIn('PRIVATE_EXCERPT',str(third.payload))
        self.assertIn('NEW',str(third.payload))
        fourth=self.prepare(session,[],[]);session.complete(fourth,completed(4))
        self.assertNotIn('previous_response_id',fourth.payload);self.assertNotIn('Explicit pinned',str(fourth.payload))

    def test_removing_attachment_keeps_selected_card_and_failed_change_never_commits(self):
        session=ResponsesReasoningSession()
        first=self.prepare(session,self.messages,self.sources,card=True);session.complete(first,completed(1))
        identity=session.snapshot()['navigation_identity']
        changed=self.prepare(session,[],[],card=True)
        self.assertIn('CARD',str(changed.payload));self.assertNotIn('PRIVATE_EXCERPT',str(changed.payload))
        session.fail(changed,'uncertain')
        self.assertEqual(session.snapshot()['navigation_identity'],identity)
        with self.assertRaises(ResponsesReasoningError):self.prepare(session,[],[],card=True)

    def test_all_destinations_account_initial_bytes_and_linked_unknown_separately(self):
        messages=[];sources=[];labels={}
        for i,destination in enumerate(('pinned','system','handoff')):
            messages.append(dict(role='system' if destination=='system' else 'user',content=f'Explicit {destination} source: {i}'))
            sources.append(dict(self.sources[0],source_id=str(i)*32,destination=destination))
            labels[i]=dict(component='attached_'+destination,source_id=str(i)*32)
        manifest=source_manifest(messages,labels);session=ResponsesReasoningSession()
        first=self.prepare(session,messages,sources);initial=inspect_payload(first.payload,manifest)
        self.assertTrue(all('attached_'+d in initial['components'] for d in ('pinned','system','handoff')))
        session.complete(first,completed(1));second=self.prepare(session,messages,sources)
        linked=inspect_payload(second.payload,manifest)
        self.assertTrue(linked['inherited_context_unknown'])
        self.assertFalse(any(k.startswith('attached_') for k in linked['components']))


if __name__=='__main__':unittest.main()

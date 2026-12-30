"""Synthetic conversation cards: views, exact revisions and shared publication."""
from copy import deepcopy
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from aurora_conversation import build_conversation_snapshot, build_conversation_view, conversation_text, resolve_conversation_source_row
from aurora_conversation_cards import export_card, card_preview, field_read_command
from aurora_conversation_card_panel import PreferencePublication
from aurora_message_card_reads import inspect_or_read
import aurora_message_card_publication as publication


def message(**values):
    return dict(message_id='fixture-one',role='assistant',content={'type':'text','text':'Original full message'},**values)


def exported(**values):
    return build_conversation_snapshot({'history_store':[message(**values)]})['retained']['rows'][0]


class CardViewTests(unittest.TestCase):
    def test_missing_description_uses_summary_with_notice_and_references(self):
        row=exported(summary='Useful summary',preferred_view='description')
        before=deepcopy(row);preview=card_preview(row)
        self.assertEqual(preview['requested'],'description');self.assertEqual(preview['effective'],'summary')
        self.assertEqual(preview['text'],'Useful summary');self.assertIn('missing; showing summary',str(preview['notices']))
        self.assertEqual(preview['links'][0]['field'],'Original');self.assertEqual(row,before)

    def test_legacy_and_empty_missing_view_options_remain_explicit(self):
        row=exported(summary='Useful summary')
        self.assertEqual(card_preview(row,'Description',missing_view='original')['effective'],'original')
        preview=card_preview(row,'Description',missing_view='empty')
        self.assertEqual(preview['effective'],'unavailable');self.assertIn('no substitute',str(preview['notices']))
        with self.assertRaises(ValueError):card_preview(row,'Description',missing_view='invent')

    def test_missing_and_empty_candidates_do_not_hide_available_original(self):
        for summary in ('',None):
            with self.subTest(summary=summary):
                row=exported(summary=summary)
                self.assertEqual(card_preview(row,'Description')['effective'],'original')
        self.assertEqual(card_preview(exported(description='',summary='Summary'),'Description')['text'],'')

    def test_missing_all_preview_sources_reports_unavailable(self):
        preview=card_preview({'card':{'fields':{}}},'Description')
        self.assertEqual(preview['text'],'[Text unavailable]');self.assertIn('Original text unavailable',str(preview['notices']))

    def test_legacy_display_unchanged_and_model_request_not_claimed(self):
        original=exported();compact=exported(description='Brief',summary='Summary',preferred_view='summary')
        self.assertEqual(conversation_text({'rows':[original]}),conversation_text({'rows':[compact]}))
        self.assertEqual(card_preview(compact)['text'],'Summary')
        self.assertEqual(card_preview(compact)['request_projection'],'unchanged')

    def test_export_revision_is_the_shared_read_revision(self):
        source=message(summary='Saved summary')
        before=deepcopy(source)
        card,_=export_card(source)
        self.assertEqual(card['revision'],inspect_or_read([source],['fixture-one'])['revision'])
        self.assertEqual(source,before)

    def test_description_links_summary_and_original_but_summary_does_not_link_description(self):
        row=exported(description='Brief',summary='Longer')
        self.assertEqual([x['field'] for x in card_preview(row,'Description')['links']],['Summary','Original'])
        self.assertEqual([x['field'] for x in card_preview(row,'Summary')['links']],['Original'])

    def test_missing_and_explicit_empty_are_distinct(self):
        absent=card_preview(exported(),'Summary')
        empty=card_preview(exported(summary=''),'Summary')
        self.assertEqual(absent['effective'],'original');self.assertIn('missing',str(absent['notices']))
        self.assertEqual(empty['effective'],'summary');self.assertEqual(empty['text'],'')

    def test_budget_omission_is_not_shortened_valid_summary(self):
        card,used=export_card(message(summary='z'*100),remaining=10)
        row=exported();row['card']=card
        self.assertEqual(used,0)
        self.assertEqual(card['fields']['summary']['status'],'omitted_export_budget')
        self.assertEqual(card_preview(row,'Summary')['effective'],'original')

    def test_view_aggregate_metadata_budget_and_unicode(self):
        rows=[dict(message(summary='🙂'*16000),message_id=str(i)) for i in range(100)]
        view=build_conversation_view(rows,source='test')
        self.assertTrue(all(row['card']['fields']['summary']['status']=='omitted_export_budget' for row in view['rows']))
        rows=[dict(message(summary='s'*16000),message_id=str(i)) for i in range(100)]
        view=build_conversation_view(rows,source='test')
        self.assertLessEqual(sum(len(row['card']['fields']['summary'].get('value','')) for row in view['rows']),128*1024)

    def test_invalid_metadata_does_not_break_original(self):
        row=exported(summary={'untrusted':'object'},files=[{'oops':'bad'}])
        preview=card_preview(row,'Summary')
        self.assertEqual(preview['text'],'Original full message')
        self.assertIn('unsupported_stored_value',str(preview['notices']))

    def test_references_are_detached_and_never_opened(self):
        reference={'uri':'missing://file','availability':'missing','revision':None}
        row=exported(files=[{'label':'Related file','roles':['read'],'reference':reference,'evidence':'claimed'}])
        with patch('builtins.open',side_effect=AssertionError('No target reads')):
            preview=card_preview(row,'Original')
        self.assertEqual(preview['links'][0]['reference']['availability'],'missing')
        preview['links'][0]['reference']['uri']='edited'
        self.assertEqual(row['card']['fields']['files']['value'][0]['reference']['uri'],'missing://file')

    def test_bounded_preview_reports_truncation_and_omitted_links(self):
        row=exported(summary='long summary',files=[{'label':'File','roles':['read'],'reference':{'uri':'x','revision':None,'availability':'unknown'},'evidence':'claimed'}])
        result=card_preview(row,'Summary',max_chars=3,max_links=1)
        self.assertEqual(result['text'],'lon');self.assertEqual(result['omitted_links'],1)
        self.assertIn('shortened',str(result['notices']))

    def test_new_metadata_invalidates_selected_old_card(self):
        row=message(summary='old');before=build_conversation_snapshot({'history_store':[row]})
        selected=before['retained']['rows'][0]
        row['summary']='new';after=build_conversation_snapshot({'history_store':[row]})
        self.assertIsNone(resolve_conversation_source_row(after,'Retained messages',selected))

    def test_all_typed_references_fit_the_inspector_bound(self):
        ref=dict(uri='fixture://source',revision=None,availability='recorded')
        row=exported(description='Brief',summary='Summary',
            files=[dict(label=f'File {i}',roles=['read'],reference=ref,evidence='claimed') for i in range(24)],
            sections=[dict(id=f's{i}',label=f'Section {i}',reference=ref) for i in range(16)])
        preview=card_preview(row,'Description')
        self.assertEqual(len(preview['links']),42)
        self.assertEqual(preview['omitted_links'],0)

    def test_read_command_uses_exact_whole_row_revision(self):
        row=exported(summary='saved')
        command=field_read_command(row,'summary')
        self.assertIn(row['card']['revision'],command)
        self.assertTrue(command.endswith(',summary,0,2048)'))
        row['message_id']='injection)';self.assertIsNone(field_read_command(row))

    def test_export_image_bytes_are_not_copied_into_card(self):
        source=message(summary='hello');source['content']={'type':'image','data':'PRIVATE_PIXELS'}
        view=build_conversation_view([source],source='test')
        self.assertNotIn('PRIVATE_PIXELS',str(view));self.assertNotIn('card',view['rows'][0])


class CardPreferenceTests(unittest.TestCase):
    def setUp(self):
        from tests.test_message_card_publication import CardPublicationTests
        self.fixture=CardPublicationTests('test_freeze_is_immutable_detached_and_idempotent')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.receipts={};self.sent=[]
        self.row=build_conversation_snapshot({'history_store':self.fixture.rows})['retained']['rows'][0]
        self.now=0

    def send(self,command):
        self.sent.append(command)
        name,raw=command.split('(',1)
        result=publication.execute(self.fixture.rt,name,raw[:-1].split(','),True)
        request=str(len(self.sent));self.receipts[request]=dict(terminal=True,history_command_results=[result])
        return dict(request_id=request,client_id='fixture')

    def session(self,**kw):
        return PreferencePublication(self.row,'Summary',root=self.fixture.root,send=self.send,
            receipt_reader=lambda root,request,**k:self.receipts[request],clock=lambda:self.now,**kw)

    def test_real_shared_freeze_publish_and_original_preservation(self):
        session=self.session();session.start();session.start();session.poll();session.poll();session.poll()
        self.assertTrue(session.done);self.assertIn('saved',session.status)
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.fixture.rows[0]['preferred_view'],'summary')
        self.assertEqual(self.fixture.rows[0]['content'],self.fixture.original[0]['content'])
        self.assertEqual(self.fixture.rows[0]['card_publication']['scope'],'message')
        self.assertEqual(len(list((self.fixture.root/'aurora_message_cards').glob('publication-*.json'))),1)

    def test_stale_freeze_prevents_publication(self):
        self.fixture.rows[0]['summary']='new'
        session=self.session();session.start();session.poll()
        self.assertTrue(session.done);self.assertEqual(len(self.sent),1)
        self.assertNotIn('preferred_view',self.fixture.rows[0])

    def test_changed_after_freeze_rejects_publish(self):
        session=self.session();session.start();self.fixture.rows[0]['summary']='changed';session.poll();session.poll()
        self.assertIn('Not confirmed',session.status);self.assertNotIn('preferred_view',self.fixture.rows[0])

    def test_timeout_never_replays_or_publishes(self):
        session=self.session();session.start();self.receipts['1']={'terminal':False}
        self.now=21;session.poll();session.poll()
        self.assertTrue(session.done);self.assertEqual(len(self.sent),1)
        self.assertIn('unknown',session.status)

    def test_missing_and_ambiguous_receipts_stop(self):
        session=self.session();session.start();self.receipts['1']['history_command_results']*=2
        session.poll();self.assertTrue(session.done);self.assertEqual(len(self.sent),1)

    def test_wrong_freeze_source_stops(self):
        session=self.session();session.start()
        self.receipts['1']['history_command_results'][0]['readback']['source_revision']='b'*64
        session.poll();self.assertTrue(session.done);self.assertEqual(len(self.sent),1)

    def test_unknown_submit_never_retries(self):
        session=self.session();session.send=lambda command:None
        session.start();session.start();session.poll()
        self.assertTrue(session.done);self.assertIn('unconfirmed',session.status)

    def test_historical_rows_read_only(self):
        for key,value in [('retained',False),('historical_revision',True),('event','observed')]:
            row=deepcopy(self.row);row[key]=value
            with self.assertRaises(ValueError):
                PreferencePublication(row,'Summary',root=self.fixture.root,send=self.send)

    def test_duplicate_submission_keeps_existing_shared_protection(self):
        session=self.session();session.start();session.poll();session.poll()
        command=self.sent[-1];request=self.send(command)
        result=self.receipts[request['request_id']]['history_command_results'][0]
        self.assertTrue(result['duplicate_suppressed'])
        self.assertEqual(len(list((self.fixture.root/'aurora_message_cards').glob('publication-*.json'))),1)


if __name__=='__main__':unittest.main()

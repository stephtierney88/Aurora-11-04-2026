"""Read-only context observations with real owners, no live provider or source resolution."""
from copy import deepcopy
import hashlib
import unittest
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog
from aurora_chat_context_preview import observe_context,MAX_RESULT_BYTES
from aurora_chat_operator import encode_request,parse_arguments
from aurora_chat_runtime import _request,prepare_plan
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_operator as fixtures


class ContextPreviewTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.OperatorTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.b=self.f.base;self.rt=self.f.rt;self.chat=self.b.a
        self.h=self.b.catalog.open_history(self.chat);self.q=self.b.q
        self.selection=dict(kind='draft',identity=dict(client_id='preview383',request_id='draft',message_id='draft'),
            text='DRAFT_OMEGA',plan=prepare_plan(self.rt,self.b.catalog,self.chat).to_dict(),context_reference=None)

    def call(self,action,**fields):return self.f.call(action,chat_id=self.chat,**fields)
    def ok(self,action,**fields):
        out=self.call(action,**fields);self.assertTrue(out['success'],out);return out['readback']
    def preview(self,selection=None,**kw):
        return self.ok('preview_context',selection=selection or self.selection,offset=0,limit=25,version=None,**kw)
    def shelf(self,ref=None,**kw):
        fields=dict(context_reference=ref,offset=0,limit=25,version=None);fields.update(kw)
        return self.ok('context_shelf',**fields)
    def save(self,text='SAVED_ALPHA',refs=None,request='context'):
        return self.h.save_context(dict(instructions=text,references=refs or []),expected_version=self.h.context()['version'],request_id=request)['context']['reference']
    def excerpt(self,p,index=0,selection=None,**kw):
        fields=dict(selection=selection or self.selection,version=p['version'],message_index=index,offset=0,limit=2048);fields.update(kw)
        return self.ok('read_context_preview',**fields)
    def state(self):
        return dict(history=self.h._load()['head_hash'],inputs=self.q.inspect(),settings=self.b.catalog.settings.inspect(self.chat),
            recovery=self.q.path.read_bytes() if self.q.path.exists() else None,response=self.h._responses.snapshot() if self.h._responses else None,
            calls=deepcopy(self.b.calls))

    def test_empty_shelf_and_preview_do_not_admit_or_create_provider_owner(self):
        before=self.state()
        with (patch.object(self.q,'enqueue',side_effect=AssertionError('no enqueue')),patch.object(self.q,'claim',side_effect=AssertionError('no claim')),
              patch.object(self.rt,'perform_model_http_request',side_effect=AssertionError('no provider'))):
            shelf=self.shelf();p=self.preview();read=self.excerpt(p)
        self.assertEqual(shelf['rows'][0]['reason'],'no_saved_context');self.assertEqual(p['message_count'],1)
        self.assertEqual(read['content'],'DRAFT_OMEGA');self.assertFalse(p['responses']['owner_exists'])
        self.assertIsNone(self.h._responses);self.assertEqual(before,self.state())

    def test_saved_available_is_not_selected_and_metadata_has_no_body(self):
        self.save(refs=[dict(label='File-looking name.txt',text='PRIVATE_REFERENCE_BODY')]);s=self.shelf();p=self.preview()
        self.assertEqual(len(s['rows']),3);self.assertTrue(all(r['state']=='available' for r in s['rows']))
        self.assertNotIn('PRIVATE_REFERENCE_BODY',str(s));self.assertNotIn('SAVED_ALPHA',str(p))
        self.assertEqual(p['selection_mode'],'opt_out');self.assertEqual(p['message_count'],1)

    def test_exact_old_selection_and_empty_version_are_distinct(self):
        old=self.save();self.selection['context_reference']=old
        self.save('LATER_BETA',request='later');p=self.preview()
        self.assertEqual(self.excerpt(p)['content'],'SAVED_ALPHA');self.assertEqual(p['selected_context_reference'],old)
        self.selection['context_reference']=self.save('',request='empty');p=self.preview()
        self.assertEqual(p['selection_mode'],'whole_snapshot');self.assertEqual(p['message_count'],1)
        self.assertTrue(any(r['kind']=='context_snapshot' and r['state']=='selected' for r in p['rows']))

    def test_shared_runtime_parity_exact_unicode_roles_and_bytes(self):
        row,_,_=self.b.enqueue(text='BEFORE\r\n');self.b.run_one(row)
        self.selection['context_reference']=self.save('\ufeffInstructions\r\n',refs=[dict(label='source',text='Blue \u03bb\n')])
        p=self.preview();body,context=_request(self.rt,self.h,dict(schema='aurora.chat-input.v2',scope=self.h.scope,
            message=dict(identity=self.selection['identity'],text=self.selection['text']),plan=self.selection['plan'],
            plan_sha256=hashlib.sha256(canonical(self.selection['plan'])).hexdigest(),context_reference=self.selection['context_reference']))
        self.assertEqual(p['runtime_payload_sha256'],context['request_sha256'])
        self.assertEqual(p['runtime_payload_bytes'],len(canonical(body)))
        self.assertEqual([self.excerpt(p,i)['content'] for i in range(p['message_count'])],[m['content'] for m in body['messages']])
        self.assertEqual(sorted(i for r in p['rows'] for i in r['message_indexes']),list(range(len(body['messages']))))
        self.assertIsNone(p['provider_wire_bytes']);self.assertIsNone(p['token_estimate'])

    def test_preview_matches_later_actual_send_without_requiring_preview_identity(self):
        p=self.preview();plan=prepare_plan(self.rt,self.b.catalog,self.chat)
        row=self.q.enqueue(self.selection['text'],identity=dict(client_id='actual',request_id='one',message_id='one'),plan=plan)['receipt']
        out=self.b.run_one(row)
        self.assertEqual(p['runtime_payload_sha256'],out['context']['request_sha256']);self.assertEqual(len(self.b.calls),1)

    def test_draft_identity_collision_does_not_bypass_duplicate_authority(self):
        plan=prepare_plan(self.rt,self.b.catalog,self.chat)
        self.q.enqueue(self.selection['text'],identity=self.selection['identity'],plan=plan)
        out=self.call('preview_context',selection=self.selection,offset=0,limit=25,version=None)
        self.assertFalse(out['success']);self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.b.calls)

    def test_input_preview_uses_frozen_fields_and_rejects_stale_version(self):
        ref=self.save();plan=prepare_plan(self.rt,self.b.catalog,self.chat)
        row=self.q.enqueue('FROZEN_INPUT',identity=self.selection['identity'],plan=plan,context=ref)['receipt']
        selection=dict(kind='input',entry_id=row['entry_id'],version=row['version']);self.save('NEW',request='new')
        p=self.preview(selection);self.assertTrue(p['fifo_eligible']);self.assertEqual(self.excerpt(p,1,selection)['content'],'FROZEN_INPUT')
        self.q.cancel(row['entry_id'],row['version'])
        self.assertFalse(self.call('preview_context',selection=selection,offset=0,limit=25,version=None)['success'])
        now=self.q.inspect()['entries'][0];selection['version']=now['version'];blocked=self.preview(selection)
        self.assertEqual(blocked['reason'],'input_not_queued');self.assertEqual(blocked['rows'],[])

    def test_pending_queue_and_nonhead_are_hypotheses_only(self):
        self.b.enqueue(request='head');row,_,_=self.b.enqueue(request='tail')
        p=self.preview();self.assertFalse(p['fifo_eligible'])
        p=self.preview(dict(kind='input',entry_id=row['entry_id'],version=row['version']))
        self.assertFalse(p['fifo_eligible']);self.assertFalse(p['dispatch_authorized'])

    def test_metadata_pages_and_excerpts_bind_same_version(self):
        ref=self.save('A'*5000,refs=[dict(label=str(i),text='R') for i in range(8)]);self.selection['context_reference']=ref
        p=self.ok('preview_context',selection=self.selection,offset=0,limit=2,version=None);rows=p['rows']
        offset=p['next_offset']
        while offset is not None:
            page=self.ok('preview_context',selection=self.selection,offset=offset,limit=2,version=p['version'])
            self.assertEqual(page['version'],p['version']);rows+=page['rows'];offset=page['next_offset']
        self.assertEqual(len(rows),p['total_rows']);self.assertEqual(len({r['row_id'] for r in rows}),len(rows))
        read=self.excerpt(p);self.assertEqual(len(read['content']),2048);self.assertEqual(read['next_offset'],2048)
        tail=self.excerpt(p,offset=4096);self.assertEqual(len(tail['content']),904)
        self.assertEqual(read['content_sha256'],tail['content_sha256']);self.assertFalse(tail['reread_source'])

    def test_changes_invalidate_pages_without_silently_refreshing(self):
        p=self.preview();self.save()
        self.assertFalse(self.call('read_context_preview',selection=self.selection,version=p['version'],message_index=0,offset=0,limit=10)['success'])
        p=self.preview();changed=dict(self.selection,text='DIFFERENT')
        self.assertFalse(self.call('preview_context',selection=changed,offset=0,limit=25,version=p['version'])['success'])
        p=self.preview();self.b.enqueue(request='queued')
        self.assertFalse(self.call('preview_context',selection=self.selection,offset=0,limit=25,version=p['version'])['success'])

    def test_foreign_context_plan_owner_and_model_actor_refuse(self):
        ref=self.save();other=self.b.catalog.open_history(self.b.b)
        foreign=other.save_context(dict(instructions='FOREIGN',references=[]),expected_version=other.context()['version'],request_id='foreign')['context']['reference']
        for selected in (dict(self.selection,context_reference=foreign),dict(self.selection,plan=prepare_plan(self.rt,self.b.catalog,self.b.b).to_dict())):
            self.assertFalse(self.call('preview_context',selection=selected,offset=0,limit=25,version=None)['success'])
        self.assertFalse(self.f.call('context_shelf',chat_id=self.chat,context_reference=ref,offset=0,limit=25,version=None,is_user=False)['success'])
        self.assertFalse(self.f.call('context_shelf',chat_id=self.chat,context_reference=ref,offset=0,limit=25,version=None,owner_id='foreign')['success'])

    def test_lock_and_active_work_allow_reads_without_cancelling_work(self):
        self.b.locked.add('execution');token=self.rt.MODEL_WORK.current()
        self.f.service.active=dict(chat_id=self.chat,entry_id='a'*64,token=token)
        try:self.preview();self.shelf();self.assertFalse(token.event.is_set())
        finally:self.f.service.active=None

    def test_cancelled_or_changed_observation_does_not_publish_stale_result(self):
        fields=dict(selection=self.selection,offset=0,limit=25,version=None);scope=dict(session_id='s',owner_id='o')
        def cancel():raise WorkCancelled('fixture')
        before=self.state()
        with self.assertRaises(WorkCancelled):observe_context(self.rt,self.b.catalog,self.chat,'preview_context',fields,controller_scope=scope,check=cancel)
        self.assertEqual(before,self.state());calls=[]
        def change():
            calls.append(1)
            if len(calls)==2:self.save()
        with self.assertRaisesRegex(Exception,'changed during observation'):
            observe_context(self.rt,self.b.catalog,self.chat,'preview_context',fields,controller_scope=scope,check=change)
        self.assertEqual(self.q.pending()['total'],0)

    def test_capacity_returns_blocked_and_shelf_still_works(self):
        with patch('aurora_chat_runtime.MAX_REQUEST_BYTES',1):
            p=self.preview();self.assertEqual(p['reason'],'request_bytes_limit');self.assertIsNone(p['runtime_payload_bytes']);self.shelf()
            self.assertIsNone(self.excerpt(p)['content'])
        with patch('aurora_chat_runtime.MAX_EVENTS',1):self.assertEqual(self.preview()['reason'],'history_capacity')
        self.assertFalse(self.b.calls);self.assertEqual(self.q.pending()['total'],0)

    def test_recorded_evidence_never_reconstructs_old_request_body(self):
        row,_,_=self.b.enqueue();out=self.b.run_one(row);turn=out['response']['inference_request_id']
        evidence=self.ok('context_request_evidence',turn_id=turn);self.assertEqual(evidence['phase'],'responded')
        self.assertFalse(evidence['request_body_recorded']);self.assertIsNone(evidence['request_body']);self.assertIsNone(evidence['source_manifest'])
        self.save('LATER');again=self.ok('context_request_evidence',turn_id=turn)
        self.assertEqual(again['input_reference'],evidence['input_reference']);self.assertFalse(again['reconstructed'])
        self.assertEqual(self.ok('context_request_evidence',turn_id='turn-'+'f'*32)['status'],'unavailable')

    def test_retained_responses_preview_never_creates_prepares_or_resets_owner(self):
        from aurora_chat_responses import ChatResponses
        from aurora_responses_reasoning import ASTRA_MODEL
        self.selection['plan']=prepare_plan(self.rt,self.b.catalog,self.chat,request_overrides={'model.transport':'responses','model.text':ASTRA_MODEL}).to_dict()
        with patch.object(ChatResponses,'__init__',side_effect=AssertionError('must not create owner')):self.preview()
        owner=self.h.responses_owner();before=owner.snapshot()
        with patch.object(owner,'prepare',side_effect=AssertionError('no reservation')),patch.object(owner,'reset',side_effect=AssertionError('no reset')):
            p=self.preview();self.excerpt(p)
        self.assertEqual(before,owner.snapshot());self.assertTrue(p['responses']['owner_exists']);self.assertFalse(p['responses']['wire_previewed'])

    def test_closed_validation_cli_roundtrip_and_bounds(self):
        common=dict(session_id='session346',owner_id=self.f.service.owner_id,chat_id=self.chat)
        good=dict(selection=self.selection,offset=0,limit=25,version=None)
        command=encode_request('preview_context',**common,**good)
        self.assertEqual(parse_arguments([command.split('(',1)[1][:-1]])['selection'],self.selection)
        for bad in (dict(good,extra=True),dict(good,limit=51),dict(good,offset=True),dict(good,offset=1),dict(good,selection=dict(self.selection,extra=True))):
            with self.assertRaises(ValueError):encode_request('preview_context',**common,**bad)
        with self.assertRaises(ValueError):encode_request('read_context_preview',**common,selection=self.selection,version=None,message_index=0,offset=0,limit=10)

    def test_reader_input_is_not_downgraded_or_claimed(self):
        from aurora_chat_reader_policy import history_reader_policy
        row=self.q.enqueue('Read history',identity=self.selection['identity'],plan=prepare_plan(self.rt,self.b.catalog,self.chat),reader_policy=history_reader_policy())['receipt']
        p=self.preview(dict(kind='input',entry_id=row['entry_id'],version=row['version']))
        self.assertEqual(p['reason'],'unsupported_profile');self.assertEqual(p['rows'],[])
        self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.b.calls)

    def test_small_metadata_budget_pages_whole_rows_and_rejects_unfit_row(self):
        self.selection['context_reference']=self.save('I',refs=[dict(label='label'+str(i),text='R') for i in range(8)])
        with patch('aurora_chat_context_preview.MAX_RESULT_BYTES',4000):
            p=self.preview();self.assertLessEqual(len(canonical(p)),4000);self.assertIsNotNone(p['next_offset'])
            self.assertEqual(len(p['rows']),p['next_offset']);self.assertGreater(p['omitted_after'],0)
        with patch('aurora_chat_context_preview.MAX_RESULT_BYTES',100):
            self.assertFalse(self.call('preview_context',selection=self.selection,offset=0,limit=25,version=None)['success'])

    def test_responses_reset_changes_observation_without_preview_resetting_it(self):
        owner=self.h.responses_owner();p=self.preview();owner.reset(owner.snapshot()['version'])
        self.assertFalse(self.call('preview_context',selection=self.selection,offset=0,limit=25,version=p['version'])['success'])

    def test_reopen_invalidates_observation_even_when_content_is_unchanged(self):
        p=self.preview();self.b.catalog.close()
        self.b.catalog=ChatCatalog(self.b.root/'catalog',legacy_root=self.b.root/'legacy',allow_settings=True)
        self.f.service.owner=self.b.catalog;self.q=self.b.q=self.b.catalog.open_inputs(self.chat);self.h=self.b.catalog.open_history(self.chat)
        self.assertFalse(self.call('preview_context',selection=self.selection,offset=0,limit=25,version=p['version'])['success'])
        self.assertEqual(self.preview()['message_count'],1);self.assertFalse(self.b.calls)

    def test_lost_ack_is_explained_without_exposing_uncertain_body(self):
        row,_,_=self.b.enqueue(text='UNCERTAIN_INPUT');publish=self.h._publish_event
        def lost(state,kind,payload,key,operation):
            out=publish(state,kind,payload,key,operation)
            if kind=='chat_turn_delivery' and payload['evidence']['phase']=='responded':raise OSError('fixture lost ack')
            return out
        with patch.object(self.h,'_publish_event',side_effect=lost):
            with self.assertRaises(Exception):self.b.run_one(row)
        p=self.preview();self.assertEqual(p['message_count'],1)
        omitted=[r for r in p['rows'] if r['state']=='omitted'];self.assertEqual(len(omitted),1)
        self.assertEqual(omitted[0]['reason'],'ordinary_reply_not_confirmed')
        self.assertNotIn('UNCERTAIN_INPUT',str(p));self.assertEqual(self.excerpt(p)['content'],'DRAFT_OMEGA')

    def test_live_retained_prefix_is_not_consumed_by_preview_or_excerpt(self):
        from types import SimpleNamespace
        from aurora_responses_reasoning import ASTRA_MODEL
        self.rt.supports_temperature_override=lambda m:m!=ASTRA_MODEL
        plan=prepare_plan(self.rt,self.b.catalog,self.chat,request_overrides={'model.transport':'responses','model.text':ASTRA_MODEL})
        def transport(packet,token):
            self.b.calls.append(deepcopy(packet));token.check()
            return SimpleNamespace(status_code=200,json=lambda:dict(id='resp_fixture383',model=ASTRA_MODEL,status='completed',usage={'input_tokens':10},
                output=[dict(type='message',role='assistant',content=[dict(type='output_text',text='Recorded reply')])])), 'api_key','fixture'
        self.rt.perform_model_http_request=transport
        row=self.q.enqueue('FIRST',identity=dict(client_id='first',request_id='first',message_id='first'),plan=plan)['receipt']
        self.b.run_one(row);self.selection['plan']=plan.to_dict();before=self.state()
        owner=self.h.responses_owner()
        with patch.object(owner,'prepare',side_effect=AssertionError('no prepare')),patch.object(owner,'reset',side_effect=AssertionError('no reset')):
            p=self.preview();self.assertEqual(p['message_count'],3);self.excerpt(p,2)
        self.assertEqual(before,self.state());self.assertEqual(owner.snapshot()['session']['previous_response_id'],'resp_fixture383')


if __name__=='__main__':unittest.main()

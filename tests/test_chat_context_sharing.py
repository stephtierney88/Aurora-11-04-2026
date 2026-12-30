"""Guarded ordinary-Chat shelf transfer, durability and projection checks."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from unittest.mock import patch

from aurora_chat_context import context_messages
from aurora_chat_context_sharing import share_references,validate_copy_record
from aurora_chat_runtime import prepare_plan
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests.test_chat_workers import ReviewerFixture


def ref(label,text):
    return dict(label=label,text=text)


class SharedReferencesTests(ReviewerFixture):
    def call(self,action,**fields):
        fields.setdefault('chat_id',self.a)
        return self.op.call(action,**fields)

    def ok(self,action,**fields):
        result=self.call(action,**fields)
        self.assertTrue(result['success'],result)
        self.assertLessEqual(len(canonical(result['readback'])),32768)
        return result['readback']

    def seed(self,refs=None):
        return self.save('PRIVATE SOURCE INSTRUCTION',refs or [
            ref('Handoff','Keep BLUE'),ref('notes.txt','DO NOT COPY'),ref('Source','C:/example/path')
        ],parent=self.b)

    def plan(self,include=(0,),replace=()):
        page=self.ok('shared_references',source_chat_id=self.b)
        return dict(source_chat_id=self.b,source_reference=page['source']['reference'],
                    target_version=page['destination']['version'],include=list(include),replace=list(replace))

    def review(self,include=(0,),replace=(),request='reviewed-copy'):
        plan=self.plan(include,replace)
        view=self.ok('preview_context_copy',copy_plan=plan,request_id=request)
        return dict(copy_plan=plan,request_id=request,review_sha256=view['review_sha256']),view

    def test_empty_source_never_initializes_either_history(self):
        page=self.ok('shared_references',source_chat_id=self.b)
        for chat,side in ((self.a,'destination'),(self.b,'source')):
            self.assertFalse(list((self.owner.root/chat/'history').iterdir()))
            self.assertEqual(page[side]['members'],[])
            self.assertIsNone(page[side]['reference'])
        self.assertFalse(self.base.calls)

    def test_metadata_excerpts_and_preview_are_bounded_and_inert(self):
        source=self.seed([ref('A','a'*2090+'☃'),ref('Private','body excluded')])
        page=self.ok('shared_references',source_chat_id=self.b)
        self.assertFalse(page['source_instructions_included'])
        self.assertNotIn('body excluded',json.dumps(page))
        self.assertNotIn('PRIVATE SOURCE',json.dumps(page))
        fields=dict(source_chat_id=self.b,side='source',context_reference=source['reference'],reference_index=0,limit=2048)
        first=self.ok('read_shared_reference',offset=0,**fields)
        second=self.ok('read_shared_reference',offset=first['next_offset'],**fields)
        self.assertEqual(first['text']+second['text'],source['config']['references'][0]['text'])
        self.assertIsNone(second['next_offset'])
        _,preview=self.review()
        self.assertTrue(preview['copy_available'])
        self.assertEqual(preview['excluded'],[1])
        self.assertFalse(preview['instructions_changed'])
        self.assertNotIn('body excluded',json.dumps(preview))
        self.assertFalse(list((self.owner.root/self.a/'history').iterdir()))
        self.assertFalse(self.base.calls)
        self.assertFalse(self.base.q.pending()['total'])

    def test_selective_copy_cannot_inject_source_instructions_or_retarget_queue(self):
        source=self.seed()
        target=self.save('LOCAL',[ref('Local','local material')])
        h=self.owner.open_history(self.a)
        plan=prepare_plan(self.rt,self.owner,self.a)
        identity=dict(client_id='copy',request_id='prior',message_id='prior')
        queued=self.base.q.enqueue('Before',identity=identity,plan=plan,context=target['reference'])['receipt']
        fields,preview=self.review((2,0))
        output=self.ok('apply_context_copy',**fields)
        self.assertFalse(output['receipt']['duplicate'])
        self.assertFalse(output['selected_for_send'])
        self.assertFalse(output['queue_changed'])
        self.assertFalse(output['runtime_activation'])
        view=h.context()
        self.assertEqual(view['reference'],output['reference'])
        self.assertEqual(view['config']['instructions'],'LOCAL')
        self.assertEqual([r['label'] for r in view['config']['references']],['Local','Source','Handoff'])
        self.assertEqual(len(canonical(view['config']))-len(canonical(target['config'])),preview['saved_bytes_delta'])
        self.assertEqual(self.base.q.read(queued['entry_id'],queued['version'])['context_reference'],target['reference'])
        self.assertEqual(h.read_context(target['reference']),target)
        self.assertEqual(self.owner.open_history(self.b).context(),source)
        self.assertFalse(self.base.calls)
        page=self.ok('context_shelf',context_reference=None,offset=0,limit=25,version=None)
        origins=[r['copied_from'] for r in page['rows'] if 'copied_from' in r]
        self.assertEqual([r['reference_index'] for r in origins],[2,0])
        self.assertEqual(origins[0]['reference'],source['reference'])
        queued_selection=dict(kind='input',entry_id=queued['entry_id'],version=queued['version'])
        actual=self.ok('preview_context',selection=queued_selection,offset=0,limit=25,version=None)
        self.assertFalse(any(r.get('copied_from') for r in actual['rows'] if r['state']=='included'))
        selection=dict(kind='draft',identity=dict(identity,request_id='later',message_id='later'),
                       text='After',plan=plan.to_dict(),context_reference=view['reference'])
        actual=self.ok('preview_context',selection=selection,offset=0,limit=25,version=None)
        self.assertEqual([r['roles'] for r in actual['rows'] if r.get('copied_from')],[['user'],['user']])
        messages,_=context_messages(h.scope,h._load()['context_latest'])
        self.assertEqual([m['role'] for m in messages],['system','user','user','user'])
        wire=json.dumps(messages)
        self.assertNotIn('PRIVATE SOURCE',wire)
        self.assertNotIn('DO NOT COPY',wire)
        self.assertNotIn(self.b,wire)
        self.assertEqual(wire.count('Keep BLUE'),1)

    def test_exact_matches_dedupe_and_normalized_conflicts_require_explicit_choice(self):
        self.seed([ref('  Ａ ','new'),ref('B','identical')])
        old=self.save('LOCAL',[ref('a','old'),ref('B','identical')])
        fields,preview=self.review((0,1))
        self.assertFalse(preview['copy_available'])
        self.assertEqual([r['action'] for r in preview['changes']],['conflict','already_present'])
        self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        fields,preview=self.review((0,1),(0,))
        self.assertTrue(preview['copy_available'])
        self.assertEqual([r['action'] for r in preview['changes']],['replace','already_present'])
        self.ok('apply_context_copy',**fields)
        h=self.owner.open_history(self.a)
        self.assertEqual(h.context()['config']['references'],[ref('  Ａ ','new'),ref('B','identical')])
        self.assertEqual(h.read_context(old['reference']),old)
        fields,preview=self.review((0,1),request='different')
        self.assertEqual(preview['issues'],['already_present'])
        self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertEqual(h.context()['revision'],2)

    def test_ambiguous_collisions_and_overflow_never_partially_save(self):
        self.seed([ref('a','one'),ref('A','two'),ref('third','x'*8000)])
        target=self.save('y'*8000,[ref(str(i),'local'*200) for i in range(7)])
        h=self.owner.open_history(self.a)
        for include,reason in (((0,1),'label_conflict'),((0,2),'reference_limit'),((2,),'byte_limit')):
            fields,preview=self.review(include)
            self.assertIn(reason,preview['issues'])
            self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertEqual(h.context(),target)

    def test_large_labels_remain_bounded_and_full_labels_are_inspectable(self):
        refs=[ref('🌱'*158+str(i),'X') for i in range(8)]
        source=self.seed(refs)
        self.save('',refs)
        page=self.ok('shared_references',source_chat_id=self.b)
        self.assertTrue(page['source']['members'][0]['label_truncated'])
        part=self.ok('read_shared_reference',source_chat_id=self.b,side='source',context_reference=source['reference'],
                     reference_index=0,offset=0,limit=4)
        self.assertEqual(part['member']['label'],refs[0]['label'])

    def test_wrong_source_or_target_version_and_wrong_controller_cannot_change_context(self):
        source=self.seed()
        fields,preview=self.review()
        self.assertFalse(self.call('apply_context_copy',**dict(fields,review_sha256='a'*64))['success'])
        self.assertFalse(self.call('apply_context_copy',**dict(fields,copy_plan=dict(fields['copy_plan'],include=[2])))['success'])
        self.op.service.owner_id='after-restart'
        self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        fields,preview=self.review()
        self.save('',[ref('Changed','new')],request='changed',parent=self.b)
        self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertFalse(self.call('read_shared_reference',source_chat_id=self.b,side='source',context_reference=source['reference'],
                                  reference_index=0,offset=0,limit=42)['success'])
        fields,_=self.review()
        new=self.save('written meanwhile')
        self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertEqual(self.owner.open_history(self.a).context(),new)

    def test_temporary_foreign_closed_and_operator_boundaries(self):
        self.seed()
        child=self.create()['child_id']
        for target,source in ((self.a,child),(child,self.b),(self.a,'chat-'+'f'*32)):
            self.assertFalse(self.call('shared_references',chat_id=target,source_chat_id=source)['success'])
        self.assertFalse(self.call('shared_references',is_user=False,source_chat_id=self.b)['success'])
        fields,_=self.review()
        self.base.locked.add('execution')
        self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertTrue(self.call('preview_context_copy',copy_plan=fields['copy_plan'],request_id='inspection')['success'])
        self.base.locked.clear()
        self.op.service.active=dict(chat_id=self.a,entry_id='held')
        try:self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        finally:self.op.service.active=None
        self.assertFalse(self.base.calls)

    def test_lost_ack_restart_and_ordinary_request_id_collision(self):
        self.seed()
        h=self.owner.open_history(self.a)
        before=h.context();fields,preview=self.review()
        original=h._store.append
        def lost(*a,**kw):
            original(*a,**kw)
            raise OSError('lost acknowledgement')
        with patch.object(h._store,'append',side_effect=lost):
            self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertTrue(h.faulted)
        self.reopen();self.op.service.owner_id='after-restart'
        self.save('new source',request='after',parent=self.b)
        observed=self.ok('inspect_context_copy',**fields)
        self.assertEqual(observed['save_status'],'confirmed')
        duplicate=self.ok('apply_context_copy',**fields)
        self.assertTrue(duplicate['receipt']['duplicate'])
        self.assertEqual(observed['reference'],duplicate['reference'])
        h=self.owner.open_history(self.a)
        self.assertEqual(h.context()['revision'],1)
        self.assertEqual(h.context()['config']['references'],[ref('Handoff','Keep BLUE')])
        repeat=dict(expected_version=before['version'],request_id=fields['request_id'])
        self.assertEqual(h.inspect_context_save(h.context()['config'],**repeat)['save_status'],'different_intent')
        with self.assertRaisesRegex(ValueError,'different intent'):h.save_context(h.context()['config'],**repeat)
        other=dict(fields,copy_plan=dict(fields['copy_plan'],include=[2]))
        self.assertEqual(self.ok('inspect_context_copy',**other)['save_status'],'different_intent')
        self.assertFalse(self.call('apply_context_copy',**other)['success'])

    def test_replay_cannot_manufacture_an_instruction_or_move_a_slot(self):
        self.seed()
        before=self.save('LOCAL',[ref('one','A')])
        fields,_=self.review();self.ok('apply_context_copy',**fields)
        h=self.owner.open_history(self.a)
        state=h._load();payload=state['context_latest']['payload']
        for kind in ('role','slot','old value','digest','decision','index'):
            changed=deepcopy(payload)
            row=changed['reference_copy']['changes'][0]
            if kind=='role':changed['config']['instructions']='from source'
            if kind=='slot':row['target_index']=0
            if kind=='old value':changed['config']['references'][0]['text']='other'
            if kind=='digest':row['sha256']='a'*64
            if kind=='decision':row['action']='replace'
            if kind=='index':row['source_index']=False
            with self.subTest(kind=kind),self.assertRaises(ValueError):
                validate_copy_record(h.scope,before['config'],changed)

    def test_two_callers_share_one_revision_and_competing_intents_never_merge(self):
        self.seed()
        fields,_=self.review()
        other,_=self.review((2,),request='other')
        def apply(_):
            token=self.rt.COMMAND_WORK.current()
            return share_references(self.owner,self.a,'apply_context_copy',fields,
                owner=dict(session_id=self.rt.COMMAND_LOG_SESSION_ID,owner_id=self.op.service.owner_id),
                check=token.check,work_token=token)
        with ThreadPoolExecutor(max_workers=2) as executor:
            # Operator commands stay on the controller thread. Race the storage
            # operation itself without patching out that production guard.
            refused=executor.submit(self.call,'apply_context_copy',**fields).result(timeout=5)
            self.assertFalse(refused['success'])
            results=list(executor.map(apply,range(2),timeout=10))
        self.assertEqual(sorted(r['receipt']['duplicate'] for r in results),[False,True])
        self.assertEqual(results[0]['reference'],results[1]['reference'])
        self.assertFalse(self.call('apply_context_copy',**other)['success'])
        self.assertEqual(self.ok('inspect_context_copy',**other)['save_status'],'not_recorded')
        self.assertEqual(self.owner.open_history(self.a).inspect()['total_events'],2)

    def test_cancellation_during_final_destination_scan_never_appends(self):
        self.seed();h=self.owner.open_history(self.a)
        fields,_=self.review()
        token=self.rt.COMMAND_WORK.current()
        snapshots=[];load=h._load
        def cancel():
            state=load();snapshots.append(state['head_hash'])
            if len(snapshots)==2:self.rt.COMMAND_WORK.cancel_if_current(token,'late cancellation')
            return state
        with patch.object(h,'_load',side_effect=cancel),self.assertRaises(WorkCancelled):
            self.call('apply_context_copy',**fields)
        self.assertEqual(h.context()['revision'],0)
        self.assertEqual(self.ok('inspect_context_copy',**fields)['save_status'],'not_recorded')

    def test_ordinary_save_ids_never_turn_into_inherited_saves(self):
        self.seed()
        self.save('local',request='existing')
        fields,_=self.review()
        fields['request_id']='existing'
        self.assertFalse(self.call('preview_context_copy',copy_plan=fields['copy_plan'],request_id='existing')['success'])
        self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertEqual(self.ok('inspect_context_copy',**fields)['save_status'],'different_intent')

    def test_preflight_charges_exact_history_cost_and_rechecks_capacity(self):
        self.seed()
        self.save('local')
        fields,preview=self.review()
        h=self.owner.open_history(self.a);before=h._load()
        with patch('aurora_chat_history.MAX_EVENTS',2):
            _,full=self.review()
            self.assertIn('history_capacity',full['issues'])
            self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        with patch('aurora_chat_history.MAX_BYTES',before['bytes']+preview['history_bytes_required']-1):
            self.assertFalse(self.call('apply_context_copy',**fields)['success'])
        self.assertEqual(h._load()['head_hash'],before['head_hash'])
        self.ok('apply_context_copy',**fields)
        self.assertEqual(h._load()['bytes']-before['bytes'],preview['history_bytes_required'])

    def test_copy_preparation_cannot_alter_or_read_text_from_unsealed_storage(self):
        self.seed();path=self.owner.root/self.a/'history'/'unrelated.txt'
        path.write_bytes(b'preserve')
        self.assertFalse(self.call('shared_references',source_chat_id=self.b)['success'])
        self.assertEqual(path.read_bytes(),b'preserve')
        self.assertEqual(list(path.parent.iterdir()),[path])

    def test_closed_shapes_and_exact_index_types(self):
        self.seed();fields,_=self.review()
        plan=fields['copy_plan']
        for bad in ([True],[0,0],[8],[-1],['0'],[],None):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.call('preview_context_copy',copy_plan=dict(plan,include=bad),request_id='invalid')
        for extra in (dict(replace=[1]),dict(system=True),dict(source_chat_id=self.a),dict(target_version='old')):
            with self.assertRaises(ValueError):self.call('preview_context_copy',copy_plan=dict(plan,**extra),request_id='invalid')
        with self.assertRaises(ValueError):
            self.call('read_shared_reference',source_chat_id=self.b,side='source',context_reference=plan['source_reference'],
                      reference_index=False,offset=0,limit=10)
        with self.assertRaises(ValueError):self.call('shared_references',source_chat_id=self.a)
        with self.assertRaises(ValueError):self.call('apply_context_copy',**dict(fields,review_sha256='wrong'))

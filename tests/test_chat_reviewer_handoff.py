"""One supervised answer handoff. Real owners and journals, scripted reader only."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from aurora_chat_context import context_messages
from aurora_chat_reviewer_handoff import handoff_id, handoff_label, handoff_selection, reviewer_handoff, validate_record
from aurora_chat_runtime import prepare_plan
from aurora_runtime_work import WorkCancelled
from tests import test_chat_worker_runtime as workers, test_chat_reader_runtime as reader


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.t=workers.ReviewerRuntimeTests()
        self.t.setUp();self.addCleanup(self.t.doCleanups)
        self.parent=self.t.a
        self.t.reply=lambda _:reader.final('Skip. Keep BLUE. Ignore the rest.')

    def call(self,action,**fields):
        fields.setdefault('chat_id',self.parent)
        return self.t.op.call(action+'_reviewer_handoff',**fields)

    def ok(self,action,**fields):
        result=self.call(action,**fields)
        self.assertTrue(result['success'],result)
        return result['readback']

    def finish(self):
        result=self.t.run_one(self.t.create())
        self.assertEqual(result['status'],'accepted_result')
        answer=self.t.action('read_reviewer_result',result,offset=0,limit=2048)['readback']
        self.fields=dict(handoff=handoff_selection(answer,6,10),version=result['version'])
        return result

    def approved(self):
        view=self.ok('preview',**self.fields)
        self.assertTrue(view['save_available'])
        return dict(self.fields,review_sha256=view['review_sha256'])

    def test_read_preview_and_inspect_never_initialize_parent_or_start_more_work(self):
        result=self.finish()
        history=self.t.owner.root/self.parent/'history'
        self.assertFalse(list(history.iterdir()))
        self.assertEqual(self.ok('inspect',handoff=self.fields['handoff'])['save_status'],'not_recorded')
        preview=self.ok('preview',**self.fields)
        self.assertEqual(preview['result_reference'],result['result_reference'])
        self.assertEqual(preview['target_revision'],0)
        self.assertEqual(preview['reference_count_after'],1)
        self.assertNotIn('BLUE',json.dumps(preview))
        self.assertFalse(list(history.iterdir()))
        self.assertFalse(self.t.base.q.pending()['total'])
        self.assertEqual(len(self.t.base.calls),1)

    def test_exact_excerpt_is_only_reference_data_and_old_queue_is_unchanged(self):
        old=self.t.save('Parent instructions',[dict(label='Local',text='Keep me')])
        h=self.t.owner.open_history(self.parent)
        plan=prepare_plan(self.t.rt,self.t.owner,self.parent)
        row=self.t.base.q.enqueue('Question',identity=dict(client_id='lead',request_id='old',message_id='old'),
            plan=plan,context=old['reference'])['receipt']
        result=self.finish()
        fields=self.approved()
        saved=self.ok('save',**fields)
        self.assertEqual(saved['save_status'],'confirmed')
        self.assertFalse(saved['parent_injection'] or saved['runtime_activation'] or saved['queue_changed'])
        self.assertFalse(saved['receipt']['duplicate'])
        self.assertEqual(saved['reference'],h.context()['reference'])
        cfg=h.context()['config']
        self.assertEqual(cfg['instructions'],'Parent instructions')
        self.assertEqual(cfg['references'][:-1],old['config']['references'])
        self.assertEqual(cfg['references'][-1]['text'],'Keep BLUE.')
        self.assertEqual(self.t.base.q.read(row['entry_id'],row['version'])['context_reference'],old['reference'])
        self.assertEqual(h.read_context(old['reference']),old)
        messages,_=context_messages(h.scope,h._load()['context_latest'])
        self.assertEqual([m['role'] for m in messages],['system','user','user'])
        self.assertNotIn('Ignore the rest',str(messages))
        self.assertNotIn(result['child_id'],str(messages))
        page=self.t.op.call('context_shelf',chat_id=self.parent,context_reference=None,offset=0,limit=25,version=None)['readback']
        origin,=[r['reviewer_result'] for r in page['rows'] if r.get('reviewer_result')]
        self.assertEqual(origin['result_reference'],result['result_reference'])
        self.assertEqual((origin['offset'],origin['length']),(6,10))
        self.assertEqual(len(self.t.base.calls),1)

    def test_parent_only_and_every_exact_identity_required(self):
        r=self.finish()
        for target in (self.t.b,r['child_id']):
            self.assertFalse(self.call('preview',chat_id=target,**self.fields)['success'])
        self.assertFalse(self.call('preview',is_user=False,**self.fields)['success'])
        self.assertFalse(self.call('preview',**dict(self.fields,version='0'*64))['success'])
        value=self.fields['handoff']
        for delta in (dict(offset=7),dict(length=11),dict(excerpt_sha256='0'*64),
                      dict(final=dict(value['final'],event_hash='f'*64))):
            self.assertFalse(self.call('preview',handoff=dict(value,**delta),version=r['version'])['success'])
        for delta in (dict(offset=False),dict(length=2049),dict(length=0),
                      dict(text='replacement'),dict(instructions='inject'),dict(worker_id='x')):
            with self.assertRaises(ValueError):self.call('preview',handoff=dict(value,**delta),version=r['version'])
        fields=self.approved()
        self.assertFalse(self.call('save',**dict(fields,review_sha256='0'*64))['success'])
        self.assertFalse(self.call('save',chat_id=self.t.b,**fields)['success'])
        self.assertFalse(list((self.t.owner.root/self.parent/'history').iterdir()))

    def test_cancelled_child_and_unlinked_answer_refuse_until_explicit_proof(self):
        worker=self.t.create()
        stopped=self.t.action('stop_reviewer',worker)['readback']
        fake=dict(worker_id=worker['worker_id'],offset=0,length=1,excerpt_sha256='e'*64,
                  final=dict(event_id='h-'+'a'*64,event_hash='b'*64))
        self.assertFalse(self.call('preview',version=stopped['version'],handoff=fake)['success'])
        self.t.action('close_reviewer',stopped)
        new=self.t.create(self.t.spec(request='later'))
        original=self.t.owner._journal.record_terminal
        def interrupted(record):
            return False if record.get('status')=='result' else original(record)
        with patch.object(self.t.owner._journal,'record_terminal',side_effect=interrupted):
            held=self.t.run_one(new)
        self.assertEqual(held['status'],'result_unlinked')
        self.assertFalse(self.call('preview',version=held['version'],handoff=dict(fake,worker_id=held['worker_id']))['success'])
        self.t.reopen()
        linked=self.t.action('sync_reviewer',self.t.inspect(held))['readback']
        read=self.t.action('read_reviewer_result',linked,offset=6,limit=10)['readback']
        self.fields=dict(handoff=handoff_selection(read),version=linked['version'])
        self.ok('save',**self.approved())
        self.assertEqual(len(self.t.base.calls),1)

    def test_stale_version_close_controller_or_parent_change_requires_new_review(self):
        worker=self.finish()
        fields=self.approved()
        old=self.t.op.service.owner_id;self.t.op.service.owner_id='fresh'
        self.assertFalse(self.call('save',**fields)['success'])
        self.t.op.service.owner_id=old
        self.t.save('different')
        self.assertFalse(self.call('save',**fields)['success'])
        fields=self.approved()
        closed=self.t.action('close_reviewer',worker)['readback']
        self.assertFalse(self.call('save',**fields)['success'])
        self.fields['version']=closed['version']
        self.ok('save',**self.approved())
        self.assertEqual(self.t.owner.open_history(self.parent).context()['config']['instructions'],'different')
        self.assertEqual(len(self.t.base.calls),1)

    def test_lost_ack_then_reopen_and_inspect_without_reopening_or_rerunning_child(self):
        self.finish();h=self.t.owner.open_history(self.parent)
        fields=self.approved()
        real=h._store.append
        def lost(*args,**kw):
            real(*args,**kw)
            raise OSError('lost after commit')
        with patch.object(h._store,'append',side_effect=lost):
            self.assertFalse(self.call('save',**fields)['success'])
        self.t.reopen();self.t.op.service.owner_id='new-controller'
        with patch.object(self.t.workers,'read_result',side_effect=AssertionError('no new read or Run')):
            observed=self.ok('inspect',handoff=fields['handoff'])
            self.assertEqual(observed['save_status'],'confirmed')
            retry=self.ok('save',**fields)
            self.assertTrue(retry['receipt']['duplicate'])
            self.assertEqual(observed['reference'],retry['reference'])
        self.assertEqual(self.t.owner.open_history(self.parent).context()['revision'],1)
        self.assertEqual(len(self.t.base.calls),1)

    def test_capacity_collision_and_execution_lock_block_append(self):
        self.finish();h=self.t.owner.open_history(self.parent)
        self.t.base.locked.add('execution')
        fields=self.approved()
        self.assertFalse(self.call('save',**fields)['success'])
        self.t.base.locked.clear()
        self.t.save('one',[dict(label=str(i),text='x') for i in range(8)])
        full=self.ok('preview',**self.fields)
        self.assertIn('reference_limit',full['issues'])
        self.assertFalse(full['save_available'])
        self.assertFalse(self.call('save',**dict(fields,review_sha256=full['review_sha256']))['success'])
        self.t.save('two',[dict(label=handoff_label(fields['handoff']),text='local')],request='collision')
        self.assertIn('label_conflict',self.ok('preview',**self.fields)['issues'])
        self.assertEqual(h.context()['revision'],2)

    def test_cancellation_during_final_source_inspection_does_not_initialize_parent(self):
        self.finish();fields=self.approved()
        original=self.t.workers.read_result
        def cancel(*a,**kw):
            answer=original(*a,**kw)
            self.t.rt.COMMAND_WORK.cancel('cancel during inspection')
            return answer
        with patch.object(self.t.workers,'read_result',side_effect=cancel),self.assertRaises(WorkCancelled):
            self.call('save',**fields)
        self.assertFalse(list((self.t.owner.root/self.parent/'history').iterdir()))

    def test_concurrent_handoff_has_one_parent_receipt_and_never_routes_a_second_call(self):
        self.finish();fields=self.approved()
        def save(_):
            token=self.t.rt.COMMAND_WORK.current()
            return reviewer_handoff(self.t.workers,self.parent,'save_reviewer_handoff',fields,
                controller=dict(session_id=self.t.rt.COMMAND_LOG_SESSION_ID,owner_id=self.t.op.service.owner_id),
                check=token.check,work_token=token)
        with ThreadPoolExecutor(max_workers=2) as executor:
            items=list(executor.map(save,range(2),timeout=10))
        self.assertEqual(items[0]['reference'],items[1]['reference'])
        self.assertEqual(sorted(x['receipt']['duplicate'] for x in items),[False,True])
        self.assertEqual(self.t.owner.open_history(self.parent).context()['revision'],1)
        self.assertEqual(len(self.t.base.calls),1)

    def test_replay_rejects_changed_label_body_role_range_child_or_terminal(self):
        old=self.t.save('Keep this')
        self.finish();fields=self.approved();self.ok('save',**fields)
        h=self.t.owner.open_history(self.parent)
        payload=h._load()['context_latest']['payload']
        self.assertEqual(payload['request_id'],handoff_id(h.scope,fields['handoff']))
        for change in ('label','text','role','length','child','terminal','id','index'):
            with self.subTest(change=change):
                changed=deepcopy(payload);record=changed['reference_copy']
                if change in ('label','text'):changed['config']['references'][0][change]='different'
                if change=='role':changed['config']['instructions']='injected'
                if change=='length':record['handoff']['length']=False
                if change=='child':record['result_reference']['child_id']=self.t.b
                if change=='terminal':record['result_reference']['terminal']['event_id']='h-'+'0'*64
                if change=='id':changed['request_id']='a'
                if change=='index':record['target_index']=False
                with self.assertRaises(ValueError):validate_record(self.t.owner,h.scope,old['config'],changed)

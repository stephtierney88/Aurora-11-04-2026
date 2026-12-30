"""Copy selected published material into existing ordinary Chat context without implicit use."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from unittest.mock import patch

from aurora_chat_context import context_messages
from aurora_chat_context_sharing import validate_copy_record
from aurora_chat_runtime import prepare_plan
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests.test_chat_project_shelves import ProjectFixture, pin, ref


class ProjectCopyTests(ProjectFixture):
    def review(self,ptr,include=(0,),replace=(),request='adopt'):
        page=self.ok('project_shelf',self.b,**ptr)
        plan=dict(shelf_id=ptr['shelf_id'],shelf_version=ptr['version'],
                  target_version=page['destination']['version'],include=list(include),replace=list(replace))
        fields=dict(request_id=request,project_copy_plan=plan)
        view=self.ok('preview_project_copy',self.b,**fields)
        return dict(fields,review_sha256=view['review_sha256']),view

    def test_multi_source_adoption_and_per_send_selection_with_lineage(self):
        local=self.save('MY RULES',[ref('local','Stay put')],parent=self.b)
        plan=prepare_plan(self.rt,self.owner,self.b)
        q=self.owner.open_inputs(self.b)
        old=q.enqueue('Before',identity=dict(client_id='project',request_id='old',message_id='old'),
                      plan=plan,context=local['reference'])['receipt']
        c=self.add()
        left=self.save('Do not inherit',[ref('one','Blue'),ref('excluded','PRIVATE')])
        right=self.save('Another instruction',[ref('two','Orange')],parent=c)
        ptr=self.publish(self.plan([pin(self.a,left),pin(c,right,priority=9),
                                   pin(self.a,left,1,exclude=[self.b])],[self.b,c]))
        fields,pv=self.review(ptr,(1,0))
        self.assertEqual(pv['excluded'],[2])
        self.assertTrue(pv['copy_available'])
        h=self.owner.open_history(self.b)
        before=h._load()['bytes']
        output=self.ok('apply_project_copy',self.b,**fields)
        self.assertFalse(output['receipt']['duplicate'])
        self.assertEqual(output['reference'],h.context()['reference'])
        self.assertEqual(h.context()['config']['instructions'],'MY RULES')
        self.assertEqual([r['label'] for r in h.context()['config']['references']],['local','two','one'])
        self.assertEqual(h._load()['bytes']-before,pv['history_bytes_required'])
        self.assertEqual(len(canonical(h.context()['config']))-len(canonical(local['config'])),pv['saved_bytes_delta'])
        self.assertEqual(q.read(old['entry_id'],old['version'])['context_reference'],local['reference'])
        self.assertEqual(h.read_context(local['reference']),local)
        self.assertFalse(self.base.calls)
        page=self.ok('context_shelf',self.b,context_reference=None,version=None,offset=0,limit=25)
        origins=[r['copied_from'] for r in page['rows'] if 'copied_from' in r]
        self.assertEqual([o['chat_id'] for o in origins],[c,self.a])
        self.assertEqual([o['shelf_index'] for o in origins],[1,0])
        self.assertEqual(origins[1]['shelf_version'],ptr['version'])
        messages,_=context_messages(h.scope,h._load()['context_latest'])
        self.assertEqual([m['role'] for m in messages],['system','user','user','user'])
        for value in ('Do not inherit','Another instruction','PRIVATE',ptr['shelf_id'],self.a,c):
            self.assertNotIn(value,json.dumps(messages))
        old_input=dict(kind='input',entry_id=old['entry_id'],version=old['version'])
        old_view=self.ok('preview_context',self.b,selection=old_input,offset=0,version=None,limit=25)
        self.assertFalse(any(r.get('copied_from') for r in old_view['rows'] if r['state']=='included'))

    def test_revoke_before_apply_and_excluded_items_do_not_initialize_destination(self):
        ptr=self.publish()
        fields,_=self.review(ptr)
        change=self.revise(ptr)
        change['items'][0]['exclude']=[self.b]
        current=self.publish(change,'exclude')
        self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])
        page=self.ok('project_shelf',self.b,**current)
        self.assertEqual(page['items'],[])
        fields['project_copy_plan']['shelf_version']=current['version']
        self.assertFalse(self.call('preview_project_copy',self.b,request_id='bad',
                                   project_copy_plan=fields['project_copy_plan'])['success'])
        self.assertFalse(list((self.owner.root/self.b/'history').iterdir()))
        self.assertFalse(self.base.calls)

    def test_source_changes_after_review_require_new_publication(self):
        ptr=self.publish()
        fields,_=self.review(ptr)
        self.save('same index',[ref('Handoff','different text')],request='changed')
        self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])
        self.assertEqual(self.ok('inspect_project_copy',self.b,**fields)['save_status'],'not_recorded')
        self.assertFalse(list((self.owner.root/self.b/'history').iterdir()))

    def test_revoked_copy_receipt_and_earlier_versions_survive_new_owner(self):
        ptr=self.publish()
        fields,_=self.review(ptr)
        h=self.owner.open_history(self.b)
        append=h._store.append
        def lost(*a,**kw):
            append(*a,**kw)
            raise OSError('saved before the response')
        with patch.object(h._store,'append',side_effect=lost):
            self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])
        self.reopen()
        self.publish(self.revise(ptr,items=[],members=[],withdraw=True),'withdraw')
        self.reopen()
        self.op.service.owner_id='new-session'
        self.assertEqual(self.shelves(self.b)['entries'],[])
        with patch('aurora_chat_project_references._snapshot',side_effect=AssertionError('source reopened')):
            result=self.ok('inspect_project_copy',self.b,**fields)
            repeat=self.ok('apply_project_copy',self.b,**fields)
        self.assertEqual(result['save_status'],'confirmed')
        self.assertTrue(repeat['receipt']['duplicate'])
        self.assertEqual(result['reference'],repeat['reference'])
        view=self.owner.open_history(self.b).context()
        self.assertEqual(view['revision'],1)
        self.assertEqual(view['config']['references'],[ref('Handoff','Blue marker')])
        wrong=dict(fields,review_sha256='f'*64)
        self.assertEqual(self.ok('inspect_project_copy',self.b,**wrong)['save_status'],'different_intent')
        self.assertFalse(self.call('apply_project_copy',self.b,**wrong)['success'])

    def test_destination_replacement_requires_one_unambiguous_explicit_match(self):
        original=self.save('LOCAL',[ref('  Ｈandoff ','red'),ref('local','ok')],parent=self.b)
        ptr=self.publish()
        r=self.ok('read_project_reference',self.b,**ptr,side='destination',
                  context_reference=original['reference'],reference_index=0,offset=0,limit=10)
        self.assertEqual(r['text'],'red')
        blocked,review=self.review(ptr)
        self.assertEqual(review['issues'],['label_conflict'])
        self.assertFalse(self.call('apply_project_copy',self.b,**blocked)['success'])
        fields,accepted=self.review(ptr,replace=(0,))
        self.assertEqual(accepted['changes'][0]['action'],'replace')
        self.ok('apply_project_copy',self.b,**fields)
        h=self.owner.open_history(self.b)
        self.assertEqual(h.context()['config'],dict(instructions='LOCAL',
            references=[ref('Handoff','Blue marker'),ref('local','ok')]))
        _,already=self.review(ptr,request='repeat')
        self.assertIn('already_present',already['issues'])
        self.save('LOCAL',[ref('Handoff','x'),ref('handoff','y')],parent=self.b,request='twice')
        _,ambiguous=self.review(ptr,replace=(0,),request='ambiguous')
        self.assertIn('label_conflict',ambiguous['issues'])
        self.assertEqual(ambiguous['changes'][0]['action'],'ambiguous_label')

    def test_exact_capacity_and_fresh_context_are_required(self):
        ptr=self.publish()
        fields,_=self.review(ptr)
        self.save('Changed locally',parent=self.b)
        self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])
        fields,_=self.review(ptr)
        self.op.service.owner_id='replacement'
        self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])
        fields,view=self.review(ptr)
        h=self.owner.open_history(self.b)
        state=h._load()
        with patch('aurora_chat_history.MAX_EVENTS',2):
            _,full=self.review(ptr)
            self.assertIn('history_capacity',full['issues'])
        with patch('aurora_chat_history.MAX_BYTES',state['bytes']+view['history_bytes_required']-1):
            self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])
        self.assertEqual(state['head_hash'],h._load()['head_hash'])
        self.save('full',[ref(str(i),'x') for i in range(8)],parent=self.b,request='full')
        _,full=self.review(ptr)
        self.assertIn('reference_limit',full['issues'])
        huge=self.save('big',[ref('Long','y'*8000)],request='long')
        ptr=self.publish(self.revise(ptr,items=[pin(self.a,huge)]),'change')
        self.save('L'*7999,[ref('local','m'*6000)],request='big',parent=self.b)
        fields,full=self.review(ptr)
        self.assertIn('byte_limit',full['issues'])
        self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])

    def test_cancel_during_last_destination_scan_retains_head(self):
        h=self.owner.open_history(self.b)
        ptr=self.publish()
        fields,_=self.review(ptr)
        snapshot=h._load()
        reader=h._load
        calls=[]
        def stop():
            calls.append(1)
            value=reader()
            if len(calls)==2:self.rt.COMMAND_WORK.cancel('late cancellation')
            return value
        with patch.object(h,'_load',side_effect=stop),self.assertRaises(WorkCancelled):
            self.call('apply_project_copy',self.b,**fields)
        self.assertEqual(h._load()['head_hash'],snapshot['head_hash'])
        self.assertFalse(self.base.calls)

    def test_repeated_request_and_concurrent_commit_never_duplicate_a_copy(self):
        ptr=self.publish()
        fields,_=self.review(ptr)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.storage('apply_project_copy',fields,self.b),range(2),timeout=10))
        self.assertEqual(sorted(r['receipt']['duplicate'] for r in results),[False,True])
        self.assertEqual(results[0]['reference'],results[1]['reference'])
        h=self.owner.open_history(self.b)
        self.assertEqual(h.context()['revision'],1)
        test=h.inspect_context_save(h.context()['config'],request_id=fields['request_id'],
                                    expected_version=fields['project_copy_plan']['target_version'])
        self.assertEqual(test['save_status'],'different_intent')

    def test_wrong_preflight_fields_and_unmanaged_crossovers_are_rejected(self):
        ptr=self.publish()
        fields,_=self.review(ptr)
        for change in (dict(include=[True]),dict(include=[]),dict(replace=[2]),
                       dict(shelf_id='other'),dict(include=[0]*2),dict(target_version=None),
                       dict(overrides={})):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.call('apply_project_copy',self.b,**dict(fields,
                    project_copy_plan=dict(fields['project_copy_plan'],**change)))
        self.save('own',parent=self.b,request='adopt')
        self.assertFalse(self.call('apply_project_copy',self.b,**fields)['success'])
        self.assertEqual(self.ok('inspect_project_copy',self.b,**fields)['save_status'],'different_intent')
        self.assertFalse(self.call('apply_project_copy',self.create()['child_id'],**fields)['success'])
        self.assertFalse(self.call('apply_project_copy',self.b,is_user=False,**fields)['success'])

    def test_replay_guards_historical_audience_origin_and_unchanged_content(self):
        before=self.save('Keep local',[ref('other','safe')],parent=self.b)
        ptr=self.publish()
        fields,_=self.review(ptr)
        self.ok('apply_project_copy',self.b,**fields)
        h=self.owner.open_history(self.b)
        saved=h._load()['context_latest']['payload']
        for issue in ('version','other','index','shift','membership','instructions','role','missing','plan'):
            copy=deepcopy(saved)
            r=copy['reference_copy']
            if issue=='version':r['plan']['shelf_version']='0'*64
            if issue=='other':r['origins'][0]['source_chat_id']=self.b
            if issue=='index':r['origins'][0]['reference_index']=False
            if issue=='shift':r['changes'][0]['target_index']=0
            if issue=='membership':r['plan']['include']=[7]
            if issue=='instructions':copy['config']['instructions']='Pushed'
            if issue=='role':copy['config']['references'][0]['text']='new'
            if issue=='missing':r['origins']=[]
            if issue=='plan':r['plan']['extra']='forged'
            with self.subTest(issue=issue),self.assertRaises(ValueError):
                validate_copy_record(h.scope,before['config'],copy,catalog=self.owner)

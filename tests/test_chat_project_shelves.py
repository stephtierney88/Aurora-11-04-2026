"""Synthetic catalogs with real settings, transcript, journal and command validation."""
from concurrent.futures import ThreadPoolExecutor
import json
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_project_references import project_request
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests.test_chat_workers import ReviewerFixture


def ref(label,text):
    return dict(label=label,text=text)


def pin(chat,view,index=0,priority=3,exclude=()):
    return dict(source_chat_id=chat,source_reference=view['reference'],reference_index=index,
                priority=priority,exclude=list(exclude))


class ProjectFixture(ReviewerFixture):
    def call(self,action,chat=None,**fields):
        return self.op.call(action,chat_id=chat or self.a,**fields)

    def ok(self,action,chat=None,**fields):
        r = self.call(action,chat,**fields)
        self.assertTrue(r['success'],r)
        view = r['readback']
        self.assertLessEqual(len(canonical(view)),32768)
        if 'project' in action:
            self.assertFalse(view['queue_changed'] or view['runtime_activation'] or view['selected_for_send'])
        return view

    def add(self,key='charlie'):
        return self.owner.create('Project Chat '+key,request_id=key)['chat']['chat_id']

    def plan(self,items=None,members=None):
        if items is None:
            source = self.save('LOCAL SOURCE INSTRUCTIONS',[ref('Handoff','Blue marker'),ref('Unselected','PRIVATE')])
            items = [pin(self.a,source)]
        return dict(shelf_id=None,expected_version=None,name='Design notes',
                    members=[self.b] if members is None else members,items=items,withdraw=False)

    def fields(self,plan,request='publish'):
        fields = dict(request_id=request,shelf_plan=plan)
        preview = self.ok('preview_project_shelf',**fields)
        self.assertTrue(preview['save_available'],preview['issues'])
        return dict(fields,review_sha256=preview['review_sha256']),preview

    def publish(self,plan=None,request='publish'):
        fields,prev = self.fields(plan or self.plan(),request)
        result = self.ok('save_project_shelf',**fields)
        self.assertEqual(result['save_status'],'confirmed')
        self.assertFalse(result['duplicate'])
        self.assertEqual(prev['version'],result['receipt']['version'])
        return dict(shelf_id=prev['shelf_id'],version=prev['version'])

    def revise(self,ptr,**changes):
        page = self.ok('project_shelf',**ptr)
        plan = dict(page['plan'],shelf_id=ptr['shelf_id'],expected_version=ptr['version'])
        return dict(plan,**changes)

    def shelves(self,chat=None,offset=0,version=None,limit=20):
        return self.ok('project_shelves',chat,offset=offset,version=version,limit=limit)

    def storage(self,action,fields,chat=None):
        token = self.rt.COMMAND_WORK.current()
        return project_request(self.owner,chat or self.a,action,fields,
            controller=dict(session_id=self.rt.COMMAND_LOG_SESSION_ID,owner_id=self.op.service.owner_id),
            check=token.check,token=token)


class ProjectShelfTests(ProjectFixture):
    def test_browse_empty_never_initializes_histories_or_opens_queues(self):
        before = self.journal().read_bytes()
        inputs = dict(self.owner._inputs)
        self.assertEqual(self.shelves()['entries'],[])
        for chat in (self.a,self.b):
            source = self.ok('project_sources',source_chat_id=chat)
            self.assertEqual(source['source']['members'],[])
            self.assertFalse(list((self.owner.root/chat/'history').iterdir()))
        self.assertEqual(before,self.journal().read_bytes())
        self.assertEqual(inputs,self.owner._inputs)
        self.assertFalse(self.base.calls)

    def test_scope_priority_and_metadata_then_bounded_read(self):
        c,other = self.add(),self.add('unrelated')
        a = self.save('LOCAL SOURCE INSTRUCTIONS',[ref('Roadmap','x'*2048+'🙂')])
        b = self.save('NO ACCESS',[ref('Private title','Private body'),ref('Unpinned','other')],parent=c)
        plan = self.plan([pin(c,b,0,1,[self.b]),pin(self.a,a,0,9)],[c,self.b])
        before = self.journal().read_bytes()
        fields,view = self.fields(plan)
        self.assertEqual([r['index'] for r in view['items']],[1,0])
        self.assertEqual(before,self.journal().read_bytes())
        self.assertIn('Earlier builds',view['compatibility_notice'])
        self.ok('save_project_shelf',**fields)
        ptr = dict(shelf_id=view['shelf_id'],version=view['version'])
        self.assertEqual(self.shelves(other)['total'],0)
        self.assertFalse(self.call('project_shelf',other,**ptr)['success'])
        self.assertEqual(self.shelves(self.b)['entries'][0]['visible_count'],1)
        from aurora_chat_project_references import _snapshot
        with patch('aurora_chat_project_references._snapshot',wraps=_snapshot) as reads:
            offered = self.ok('project_shelf',self.b,**ptr)
            self.assertNotIn(c,[x.args[1] for x in reads.call_args_list])
        self.assertEqual(offered['excluded_count'],1)
        self.assertIsNone(offered['plan'])
        self.assertEqual(offered['items'][0]['member']['label'],'Roadmap')
        for private in ('NO ACCESS','Private','Unpinned','LOCAL SOURCE INSTRUCTIONS','xxxx',c):
            self.assertNotIn(private,json.dumps(offered))
        for private in ('Roadmap','xxxx','Private','NO ACCESS','LOCAL SOURCE INSTRUCTIONS'):
            self.assertNotIn(private,self.journal().read_text('utf8'))
        read = dict(ptr,side='source',reference_index=1,context_reference=a['reference'],offset=0,limit=2048)
        first = self.ok('read_project_reference',self.b,**read)
        self.assertEqual(first['text'],'x'*2048)
        self.assertEqual(first['next_offset'],2048)
        read['offset'] = 2048
        self.assertEqual(self.ok('read_project_reference',self.b,**read)['text'],'🙂')
        read.update(reference_index=0,context_reference=b['reference'],offset=0)
        self.assertFalse(self.call('read_project_reference',self.b,**read)['success'])
        self.assertEqual(self.ok('project_shelf',c,**ptr)['excluded_count'],0)
        self.assertFalse(self.base.calls)

    def test_changed_or_missing_sources_are_never_substituted_and_can_be_withdrawn(self):
        ptr = self.publish()
        old = self.ok('project_shelf',self.b,**ptr)['items'][0]
        self.save('NEW',[ref('new title','new body')],request='new')
        current = self.ok('project_shelf',self.b,**ptr)
        self.assertEqual(current['items'][0]['status'],'source_changed')
        self.assertNotIn('new title',str(current))
        self.assertFalse(self.call('read_project_reference',self.b,**ptr,side='source',reference_index=0,
            context_reference=old['source_reference'],offset=0,limit=9)['success'])
        plan = self.revise(ptr,withdraw=True,members=[],items=[])
        history = self.owner.open_history(self.a)
        with patch.object(history,'_load',side_effect=ChatCatalogBlocked('lost source')):
            r = self.ok('project_shelf',self.b,**ptr)
            self.assertEqual(r['items'][0]['status'],'source_unavailable')
            self.assertNotIn('member',r['items'][0])
            withdrawn = self.publish(plan,'withdraw')
        self.assertFalse(self.call('project_shelf',self.b,**withdrawn)['success'])
        self.assertEqual(self.shelves(self.b)['total'],0)
        self.assertEqual(self.shelves()['entries'][0]['status'],'withdrawn')
        self.assertFalse(self.call('project_shelf',**ptr)['success'])

    def test_update_and_reopen_publication_scope_remain_exact(self):
        c = self.add()
        original = self.plan()
        ptr = self.publish(original)
        old = self.shelves(self.b)
        change = self.revise(ptr,members=[c],name='Second')
        one,_ = self.fields(change,'other')
        new = self.publish(change,'second')
        self.assertFalse(self.call('save_project_shelf',**one)['success'])
        self.assertFalse(self.call('project_shelves',self.b,offset=0,version=old['version'],limit=1)['success'])
        self.reopen()
        self.assertEqual(self.shelves(self.b)['total'],0)
        self.assertEqual(self.shelves(c)['entries'][0]['revision'],2)
        self.assertEqual(self.ok('project_shelf',c,**new)['shelf']['name'],'Second')
        self.assertFalse(self.call('project_shelf',c,**ptr)['success'])
        repeated = self.revise(new)
        review = self.ok('preview_project_shelf',shelf_plan=repeated,request_id='unchanged')
        self.assertIn('unchanged',review['issues'])
        self.assertFalse(review['save_available'])

    def test_page_versions_reject_changed_controller_and_members_and_bad_limits(self):
        self.add()
        page = self.ok('project_chats',offset=0,version=None,limit=2)
        self.assertEqual((page['next_offset'],page['total']),(2,3))
        self.assertEqual(self.ok('project_chats',offset=2,version=page['version'],limit=2)['next_offset'],None)
        self.op.service.owner_id='other'
        self.assertFalse(self.call('project_chats',offset=2,version=page['version'],limit=2)['success'])
        for kw in [dict(offset=1,limit=2),dict(offset=0,limit=21),dict(offset=True,limit=1)]:
            with self.assertRaises(ValueError):
                self.call('project_shelves',version=None,**kw)

    def test_preview_cannot_publish_newer_sources_or_survive_controller_change(self):
        plan=self.plan()
        fields,_=self.fields(plan)
        before=self.journal().read_bytes()
        self.op.service.owner_id='new-owner'
        self.assertFalse(self.call('save_project_shelf',**fields)['success'])
        fields,_=self.fields(plan)
        updated=self.save('updated',[ref('New','inert')],request='next')
        self.assertFalse(self.call('save_project_shelf',**fields)['success'])
        self.assertEqual(self.journal().read_bytes(),before)
        pv=self.ok('preview_project_shelf',shelf_plan=plan,request_id='still-stale')
        self.assertIn('source_changed',pv['issues'])
        plan['items'][0]['source_reference']=updated['reference']
        ptr=self.publish(plan)
        self.assertEqual(self.ok('project_shelf',self.b,**ptr)['items'][0]['member']['label'],'New')

    def test_strict_preflight_and_membership_guards(self):
        plan=self.plan()
        item=plan['items'][0]
        for change in [dict(members=[self.a]),dict(members=[self.b]*2),dict(items=[]),
                       dict(name=' bad'),dict(expected_version='0'*64),dict(withdraw=True),
                       dict(unknown=1),dict(items=[item,item]),
                       *[dict(items=[dict(item,**bad)]) for bad in
                         (dict(reference_index=False),dict(priority=True),dict(priority=10),
                          dict(exclude=[self.a]),dict(exclude=[self.b]*2),dict(source_reference=None),
                          dict(source_chat_id='chat-'+'c'*32),dict(text='NEVER'))]]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.call('preview_project_shelf',shelf_plan=dict(plan,**change),request_id='preview')
        child=self.create()['child_id']
        for bad in [child,'chat-'+'f'*32]:
            self.assertFalse(self.call('preview_project_shelf',shelf_plan=dict(plan,members=[bad]),request_id='p')['success'])
            self.assertFalse(self.call('project_sources',source_chat_id=bad)['success'])
            self.assertFalse(self.call('project_shelves',bad,offset=0,limit=10,version=None)['success'])
        chats=self.ok('project_chats',offset=0,limit=20,version=None)
        self.assertNotIn(child,str(chats))
        self.assertFalse(self.call('project_sources',is_user=False,source_chat_id=self.a)['success'])
        fields,_=self.fields(plan)
        self.base.locked.add('execution')
        self.assertFalse(self.call('save_project_shelf',**fields)['success'])
        self.base.locked.clear()
        self.op.service.active={'chat_id':self.a,'entry_id':'active'}
        try:self.assertFalse(self.call('save_project_shelf',**fields)['success'])
        finally:self.op.service.active=None

    def test_lost_terminal_receipt_is_idempotent_across_reopen_and_different_intent(self):
        fields,preview=self.fields(self.plan())
        original=self.owner._journal.record_terminal
        def lost(receipt):
            self.assertTrue(original(receipt))
            raise OSError('terminal durable, reply lost')
        with patch.object(self.owner._journal,'record_terminal',lost):
            self.assertFalse(self.call('save_project_shelf',**fields)['success'])
        self.assertTrue(self.owner._faulted)
        self.reopen()
        self.op.service.owner_id='reopened'
        before=self.journal().read_bytes()
        observed=self.ok('inspect_project_shelf_save',**fields)
        self.assertEqual(observed['save_status'],'confirmed')
        duplicate=self.ok('save_project_shelf',**fields)
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(duplicate['receipt']['version'],preview['version'])
        self.assertEqual(duplicate['receipt'],observed['receipt'])
        different=dict(fields,shelf_plan=dict(fields['shelf_plan'],name='Other'))
        self.assertEqual(self.ok('inspect_project_shelf_save',**different)['save_status'],'different_intent')
        self.assertFalse(self.call('save_project_shelf',**different)['success'])
        self.assertFalse(self.op.call('create',title='Reused',request_id='publish')['success'])
        self.assertEqual(self.journal().read_bytes(),before)

    def test_pending_withdrawal_hides_prior_shelf_and_is_never_retried(self):
        ptr=self.publish()
        fields,_=self.fields(self.revise(ptr,members=[],items=[],withdraw=True),'stop-sharing')
        with patch.object(self.owner._journal,'record_terminal',return_value=False):
            self.assertFalse(self.call('save_project_shelf',**fields)['success'])
        self.reopen()
        before=self.journal().read_bytes()
        self.assertEqual(self.shelves()['entries'][0]['pending_request'],'stop-sharing')
        self.assertEqual(self.shelves(self.b)['entries'],[])
        self.assertFalse(self.call('project_shelf',self.b,**ptr)['success'])
        self.assertEqual(self.ok('inspect_project_shelf_save',**fields)['save_status'],'pending')
        self.assertFalse(self.call('save_project_shelf',**fields)['success'])
        self.assertEqual(self.journal().read_bytes(),before)

    def test_cancellation_before_and_after_reservation_never_manufactures_a_terminal(self):
        fields,_=self.fields(self.plan())
        before=self.journal().read_bytes()
        from aurora_chat_project_references import resolve_items
        def stop(*a,**kw):
            result=resolve_items(*a,**kw)
            self.rt.COMMAND_WORK.cancel('before reserve')
            return result
        with patch('aurora_chat_project_references.resolve_items',stop),self.assertRaises(WorkCancelled):
            self.call('save_project_shelf',**fields)
        self.assertEqual(self.journal().read_bytes(),before)
        reserve=self.owner._journal.reserve
        def interrupt(*a,**kw):
            r=reserve(*a,**kw)
            self.rt.COMMAND_WORK.cancel('after reserve')
            return r
        with patch.object(self.owner._journal,'reserve',interrupt),self.assertRaises(WorkCancelled):
            self.call('save_project_shelf',**fields)
        self.reopen()
        self.assertEqual(self.ok('inspect_project_shelf_save',**fields)['save_status'],'pending')
        self.assertEqual(self.shelves(self.b)['total'],0)

    def test_competing_identical_publications_append_once(self):
        fields,_=self.fields(self.plan())
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.storage('save_project_shelf',fields),range(2),timeout=20))
        self.assertEqual(sorted(r['duplicate'] for r in results),[False,True])
        self.assertEqual(self.owner._project_writes,1)
        self.assertEqual(self.shelves()['total'],1)

    def test_catalog_rejects_changed_plan_unrecognized_receipt_or_duplicate_terminal(self):
        self.publish()
        self.owner.close()
        original=self.journal().read_bytes()
        rows=original.splitlines()
        for case in ('member','digest','schema','repeat','message','tail'):
            value=json.loads(rows[-1])
            if case=='member':value['receipt']['plan']['members']=[]
            if case=='digest':value['receipt']['version']='2'*64
            if case=='schema':value['receipt']['schema']='other'
            if case=='message':value['message_id']='wrong'
            changed=b'\n'.join(rows[:-1]+[json.dumps(value).encode()])+b'\n'
            if case=='repeat':changed+=rows[-1]+b'\n'
            if case=='tail':changed+=b'{'
            self.journal().write_bytes(changed)
            with self.subTest(case=case),self.assertRaises((ChatCatalogBlocked,ValueError)):
                with ChatCatalog(self.owner.root,legacy_root=self.base.root/'legacy',allow_settings=True):pass
        self.journal().write_bytes(original)
        with self.assertRaises(ChatCatalogBlocked):
            with ChatCatalog(self.owner.root,legacy_root=self.base.root/'legacy'):pass
        self.reopen()
        self.assertEqual(self.shelves()['total'],1)

    def test_capacity_exhaustion_cannot_reserve_or_evict_old_data(self):
        plan=self.plan()
        before=self.journal().read_bytes()
        for setting in ('MAX_WRITES','MAX_JOURNAL_BYTES'):
            with patch('aurora_chat_project_shelves.'+setting,0):
                preview=self.ok('preview_project_shelf',shelf_plan=plan,request_id='cap')
                self.assertFalse(preview['save_available'])
                self.assertFalse(self.call('save_project_shelf',shelf_plan=plan,request_id='cap',
                                          review_sha256=preview['review_sha256'])['success'])
        self.assertEqual(before,self.journal().read_bytes())

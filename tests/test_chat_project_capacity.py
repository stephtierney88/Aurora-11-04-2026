"""Opt-in larger project fixtures. Use only temporary catalogs and synthetic data."""
from time import perf_counter

from aurora_chat_project_shelves import MAX_WRITES
from aurora_execution_history import canonical
from tests.test_chat_project_shelves import ProjectFixture, pin, ref


class ProjectShelfCapacityTests(ProjectFixture):
    def test_long_labels_max_exclusions_and_extreme_legal_sources(self):
        members=[self.b]+[self.add('other'+str(i)) for i in range(15)]
        saved=self.save('',[ref('\u0001'*159+str(k),'a') for k in range(8)])
        plan=self.plan([pin(self.a,saved,i,exclude=members) for i in range(8)],members)
        plan.update(name='📌'*80)
        _,publication=self.fields(plan,'p'*96)
        ptr=self.publish(plan,'p'*96)
        owner=self.ok('project_shelf',**ptr)
        self.assertEqual((owner['excluded_count'],len(owner['items'])),(0,8))
        hidden=self.ok('project_shelf',self.b,**ptr)
        self.assertEqual((hidden['items'],hidden['excluded_count']),([],8))
        revision=self.revise(ptr,name='🌱'*80)
        _,preview=self.fields(revision,'q'*96)
        self.assertLessEqual(max(len(canonical(v)) for v in (owner,preview,publication)),32768)
        self.assertEqual(preview['before'],plan)
        self.assertEqual(preview['plan'],revision)

    def test_catalog_full_eight_distinct_sources_one_changed_and_one_frozen_copy(self):
        members=[self.b]+[self.add('member'+str(i)) for i in range(7)]
        refs=[]
        for i,source in enumerate([self.a]+members[1:]):
            view=self.save('LOCAL',[ref('Source '+str(i),'x'*400)],parent=source)
            refs.append(pin(source,view,priority=i))
        for i in range(119):
            self.add('outside-'+str(i))
        page=self.ok('project_chats',offset=0,limit=20,version=None)
        self.assertEqual(page['total'],128)
        seen=[]
        while True:
            seen.extend(r['chat_id'] for r in page['entries'])
            if page['next_offset'] is None:break
            page=self.ok('project_chats',offset=page['next_offset'],limit=20,version=page['version'])
        self.assertEqual(len(set(seen)),128)
        clock=perf_counter()
        ptr=self.publish(self.plan(refs,members))
        published=perf_counter()
        page=self.ok('project_shelf',self.b,**ptr)
        shown=perf_counter()
        self.assertEqual([r['index'] for r in page['items']],list(reversed(range(8))))
        cp=dict(shelf_id=ptr['shelf_id'],shelf_version=ptr['version'],
                target_version=page['destination']['version'],include=list(range(8)),replace=[])
        fields=dict(project_copy_plan=cp,request_id='copy-all')
        decision=self.ok('preview_project_copy',self.b,**fields)
        reviewed=perf_counter()
        fields['review_sha256']=decision['review_sha256']
        self.ok('apply_project_copy',self.b,**fields)
        copied=perf_counter()
        self.save('No references',parent=members[-1],request='clear')
        self.reopen()
        self.assertEqual(self.ok('project_shelf',self.b,**ptr)['items'][0]['status'],'source_changed')
        self.assertTrue(self.ok('apply_project_copy',self.b,**fields)['receipt']['duplicate'])
        self.assertEqual(len(self.owner.open_history(self.b).context()['config']['references']),8)
        self.assertFalse(self.base.calls)
        print('128 Chats in seconds, preview+publish, read, review, apply',
              [round(b-a,3) for a,b in zip((clock,published,shown,reviewed),(published,shown,reviewed,copied))])

    def test_last_publication_limit_preserves_observation_existing_settings_and_receipts(self):
        plan=self.plan()
        for i in range(MAX_WRITES):
            ptr=self.publish(dict(plan,name=f'Group {i}'),'max-'+str(i))
        self.reopen()
        page=self.shelves(self.b)
        self.assertEqual(page['total'],MAX_WRITES)
        prior=self.journal().read_bytes()
        denied=self.ok('preview_project_shelf',shelf_plan=plan,request_id='over')
        self.assertIn('publication_limit',denied['issues'])
        self.assertFalse(self.call('save_project_shelf',shelf_plan=plan,request_id='over',
                                    review_sha256=denied['review_sha256'])['success'])
        self.assertEqual(prior,self.journal().read_bytes())
        self.assertEqual(self.ok('project_shelf',self.b,**ptr)['shelf']['revision'],1)
        # A full publication quota cannot strand a shared reference.
        revocation=self.revise(ptr,members=[],items=[],withdraw=True)
        withdrawn=self.publish(revocation,'at-capacity')
        self.reopen()
        self.assertEqual(self.shelves(self.b)['total'],MAX_WRITES-1)
        self.assertEqual(self.ok('project_shelf',**withdrawn)['shelf']['status'],'withdrawn')
        self.assertFalse(self.call('project_shelf',self.b,**ptr)['success'])
        again=self.revise(withdrawn,name='renamed')
        self.assertIn('unchanged',self.ok('preview_project_shelf',shelf_plan=again,request_id='again')['issues'])
        settings=self.owner.settings
        settings.save(self.a,{},expected_version=settings.inspect(self.a)['version'],request_id='settings-still-work')
        self.assertEqual(settings.inspect(self.a)['revision'],1)
        self.assertFalse(self.base.calls)

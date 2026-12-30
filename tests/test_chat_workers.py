"""TW1. Owned catalogs and real Chat stores. No live transport or desktop actions."""
import json
import os
import unittest
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_history import ChatHistory
from aurora_chat_inputs import ChatInputs
from aurora_chat_reader_runtime import run_reader_input
from aurora_chat_runtime import prepare_plan, run_input
from aurora_chat_worker_material import child_request, worker_spec
from aurora_chat_workers import TemporaryReviewers
from aurora_control_plane import control_plane_paths
from aurora_execution_history import HistoryError, canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_operator as operators


class ReviewerFixture(unittest.TestCase):
    def setUp(self):
        self.op = operators.OperatorTests()
        self.op.setUp()
        self.addCleanup(self.op.doCleanups)
        self.base = self.op.base
        self.rt = self.base.runtime
        self.a, self.b = self.base.a, self.base.b
        self.owner = self.base.catalog
        self.workers = TemporaryReviewers(self.rt, self.owner)

    def reopen(self):
        self.owner.close()
        self.owner = self.base.catalog = self.op.service.owner = ChatCatalog(
            self.base.root/'catalog', legacy_root=self.base.root/'legacy', allow_settings=True)
        self.workers = TemporaryReviewers(self.rt, self.owner)

    def spec(self, request='demo', **kwargs):
        return worker_spec(client_id='test-reviews', request_id=request,
                           objective=kwargs.pop('objective', 'Review the copied evidence.'), **kwargs)

    def create(self, spec=None, parent=None):
        spec = spec or self.spec()
        parent = parent or self.a
        pv = self.workers.preview(parent, spec)
        return self.workers.create(parent, spec, pv['review_sha256'])

    def save(self, instructions='', refs=None, request='save', parent=None):
        h = self.owner.open_history(parent or self.a)
        config = dict(instructions=instructions, references=refs or [])
        return h.save_context(config, expected_version=h.context()['version'], request_id=request)['context']

    def original(self, text, *, parent=None):
        parent = parent or self.a
        r, _, _ = self.base.enqueue(chat=parent, text=text)
        h = self.owner.open_history(parent)
        event = h.record_input(r['entry_id'], r['version'])
        self.owner.open_inputs(parent).cancel(r['entry_id'],r['version'])
        return dict(event_id=event['event_id'], event_hash=event['event_hash'], offset=0, length=len(text))

    def journal(self):
        return control_plane_paths(self.owner.root)['mutation_log']


class CreationTests(ReviewerFixture):
    def test_no_selection_has_no_parent_history_side_effect_or_implicit_material(self):
        parent_history = self.owner.root / self.a / 'history'
        before = self.journal().read_bytes()
        spec = self.spec()
        pv = self.workers.preview(self.a, spec)
        self.assertEqual(before, self.journal().read_bytes())
        self.assertEqual(pv['references'], [])
        result = self.workers.create(self.a, spec, pv['review_sha256'])
        self.assertFalse(result['selected_snapshot'])
        self.assertEqual(result['status'], 'queued')
        self.assertFalse(list(parent_history.iterdir()))
        self.assertFalse(self.base.calls)
        h = self.owner.open_history(result['child_id'])
        self.assertEqual(h.context()['config'], dict(instructions='',references=[]))
        self.assertEqual(h.inspect()['total_events'], 2)
        self.assertFalse(self.base.q.pending()['total'])

    def test_explicit_empty_snapshot_has_distinct_lineage(self):
        empty = self.save()
        r = self.create(self.spec(context_reference=empty['reference']))
        self.assertTrue(r['selected_snapshot'])
        self.assertNotEqual(r['context_reference'], empty['reference'])
        with self.assertRaises(ValueError):
            self.owner.open_history(r['child_id']).read_context(empty['reference'])

    def test_old_snapshot_plus_bounded_original_is_exact_and_non_promoting(self):
        saved = self.save('Keep line breaks.\n', [dict(label='old', text='first')])
        self.save('Do not copy the new version', request='new')
        part = self.original('secret: KEEP 🍋   / secret')
        part.update(offset=8, length=6)
        spec = self.spec(context_reference=saved['reference'], excerpts=[part], limits={'tool_calls':1})
        preview = self.workers.preview(self.a, spec)
        source = preview['sources']['excerpts'][0]
        self.assertEqual((source['role'],source['omitted_before'],source['omitted_after']), ('reference',8,11))
        self.assertEqual(preview['instruction_chars'],len('Keep line breaks.\n'))
        created = self.workers.create(self.a, spec, preview['review_sha256'])
        self.save('Later edits stay private', request='later')
        child = self.owner.open_history(created['child_id'])
        config = child.context()['config']
        self.assertEqual(config['instructions'], 'Keep line breaks.\n')
        self.assertEqual([s['text'] for s in config['references']], ['first', 'KEEP 🍋'])
        self.assertNotIn('secret', str(config))
        self.assertEqual(created['policy']['limits']['tool_calls'],1)
        self.assertNotIn('test-synthetic-key',self.journal().read_text('utf8'))
        self.assertNotIn('KEEP',self.journal().read_text('utf8'))

    def test_invalid_foreign_or_inexact_selection_cannot_allocate(self):
        foreign = self.original('A private sibling message', parent=self.b)
        original = self.original('hello')
        for part in (foreign, dict(original, event_hash='0'*64),dict(original,length=6),dict(original,offset=4)):
            with self.assertRaises(ValueError):
                self.workers.preview(self.a, self.spec(excerpts=[part]))
        for part in (dict(original, offset=-1),dict(original, length=2049),dict(original, length=True)):
            with self.assertRaises(ValueError):
                self.spec(excerpts=[part])
        with self.assertRaises(ValueError):
            self.spec(excerpts=[original,original])
        with self.assertRaises(ValueError):
            self.workers.preview(self.a, self.spec(context_reference=self.save(parent=self.b)['reference']))
        self.assertEqual(self.owner.list_chats()['total'],2)

    def test_selected_material_is_never_silently_trimmed(self):
        part = self.original('more than fits')
        many = self.save(refs=[dict(label=str(n),text='a') for n in range(8)])
        full = self.save('a'*8000,[dict(label='b',text='c'*8000)],request='full')
        with self.assertRaisesRegex(ValueError,'9/8'):
            self.workers.preview(self.a, self.spec(context_reference=many['reference'],excerpts=[part]))
        large = self.original('z'*2048, parent=self.b)
        other = self.save('a'*8000,full['config']['references'],parent=self.b)
        with self.assertRaisesRegex(ValueError,'16384'):
            self.workers.preview(self.b,self.spec(context_reference=other['reference'],excerpts=[large]))
        for kw in [dict(limits={'tool_calls':5}),dict(limits={'shell':1}),dict(lifetime_seconds=0),
                   dict(lifetime_seconds=True),dict(lifetime_seconds=3601),dict(objective='a'*4097),dict(objective=' ')]:
            with self.assertRaises(ValueError):self.spec(**kw)
        self.assertFalse(self.base.calls)

    def test_effective_plan_rebased_and_frozen_with_real_parent_source(self):
        before = self.owner.settings.inspect(self.a)
        self.owner.settings.save(self.a, {'auth.mode':'openai_chatgpt','model.text':'preferred'},
                                 expected_version=before['version'], request_id='prefs')
        spec = self.spec(overrides={'auth.mode':'api_key'})
        pv = self.workers.preview(self.a,spec)
        self.assertEqual(pv['parent_effective']['auth.mode']['source'],'chat_override')
        self.assertEqual(pv['effective']['auth.mode']['source'],'request_override')
        self.assertEqual(pv['effective']['model.text']['source'],'provided_default')
        r = self.workers.create(self.a,spec,pv['review_sha256'])
        self.assertEqual(r['route'],'api_key')
        self.assertEqual(r['model'],'preferred')
        self.assertEqual(self.owner.settings.inspect(self.a)['overrides']['auth.mode'],'openai_chatgpt')
        self.assertEqual(self.owner.settings.inspect(r['child_id'])['revision'],0)
        self.owner.settings.save(self.a,{},expected_version=self.owner.settings.inspect(self.a)['version'],request_id='reset')
        dup = self.workers.create(self.a,spec,pv['review_sha256'])
        self.assertEqual(dup['model'],'preferred')
        self.assertTrue(dup['duplicate_suppressed'])
        self.assertFalse(self.base.calls)

    def test_responses_requires_explicit_override_and_parent_change_invalidates_preview(self):
        old = self.owner.settings.inspect(self.a)
        pv = self.workers.preview(self.a,self.spec())
        self.owner.settings.save(self.a, {'model.transport':'responses'}, expected_version=old['version'], request_id='prefs')
        with self.assertRaisesRegex(ValueError,'Chat Completions'):self.workers.preview(self.a,self.spec())
        with self.assertRaises(ValueError):self.workers.create(self.a,self.spec(),pv['review_sha256'])
        spec = self.spec(overrides={'model.transport':'chat_completions'})
        self.assertEqual(self.create(spec)['status'],'queued')
        self.assertEqual(self.owner.settings.inspect(self.a)['overrides']['model.transport'],'responses')

    def test_changed_intent_or_parent_conflicts_duplicate_survives_restart(self):
        spec = self.spec()
        pv = self.workers.preview(self.a,spec)
        r = self.workers.create(self.a,spec,pv['review_sha256'])
        before = self.journal().read_bytes()
        for parent, value in [(self.a,dict(spec,objective='Changed')), (self.b,spec)]:
            with self.assertRaises(ValueError):self.workers.create(parent,value,pv['review_sha256'])
        self.reopen()
        dup = self.workers.create(self.a,spec,pv['review_sha256'])
        self.assertEqual(dup['decision'],'duplicate_terminal')
        self.assertEqual(dup['status'],'held')
        self.assertEqual(dup['entry_id'],r['entry_id'])
        self.assertEqual(self.owner.list_chats()['total'],3)
        self.assertFalse(self.owner.open_inputs(r['child_id']).pending()['total'])
        self.assertEqual(before,self.journal().read_bytes())
        self.assertFalse(self.base.calls)

    def test_stale_preview_and_changed_defaults_refuse_before_admission(self):
        spec = self.spec()
        pv = self.workers.preview(self.a,spec)
        with patch('aurora_chat_workers.time.monotonic',return_value=1e12):
            with self.assertRaisesRegex(ValueError,'expired'):self.workers.create(self.a,spec,pv['review_sha256'])
        self.owner.settings.save(self.a,{'model.text':'other'},expected_version=self.owner.settings.inspect(self.a)['version'],request_id='new')
        with self.assertRaisesRegex(ValueError,'preview changed'):self.workers.create(self.a,spec,pv['review_sha256'])
        self.assertFalse(self.owner._workers)

    def test_managed_child_cannot_escape_through_shared_owners(self):
        created = self.create()
        child, wid = created['child_id'], created['worker_id']
        h, q = self.owner.open_history(child), self.owner.open_inputs(child)
        e,v = created['entry_id'], created['input_version']
        ctx=h.context()
        prefs=self.owner.settings.inspect(child)['version']
        binding=q.reader_binding(e,v)
        plan=prepare_plan(self.rt,self.owner,child)
        ident=dict(client_id='a',request_id='b',message_id='c')
        for operation in (
                lambda:self.workers.preview(child,self.spec('nested')),
                lambda:self.owner.create('Temporary reviewer',request_id=child_request(wid)),
                lambda:self.owner.settings.save(child,{},expected_version=prefs,request_id='p'),
                lambda:self.owner.settings.restore(child,prefs,expected_version=prefs,request_id='r'),
                lambda:h.save_context(ctx['config'],expected_version=ctx['version'],request_id='injection'),
                lambda:h.record_input(e,v),
                lambda:q.enqueue('foreign',identity=ident,plan=plan),
                lambda:q.enqueue('foreign',identity=ident,plan=plan,_permit=True),
                lambda:q.cancel(e,v),lambda:q.retry(e,v,allow_uncertain=True),
                lambda:q.claim(e,v,reader_binding=binding),
                lambda:run_input(self.rt,self.owner,child,e,v),
                lambda:run_reader_input(self.rt,self.owner,child,e,v)):
            with self.assertRaises((ValueError,ChatCatalogBlocked)):operation()
        self.assertEqual(q.pending()['total'],1)
        self.assertEqual(h.inspect()['total_events'],2)
        self.assertFalse(self.base.calls)
        self.assertEqual(self.base.enqueue(chat=self.b)[0]['phase'],'queued')

    def test_operator_only_closed_schema_and_exact_parent(self):
        args = dict(chat_id=self.a,spec=self.spec())
        self.assertFalse(self.op.call('preview_reviewer',is_user=False,**args)['success'])
        with self.assertRaises(ValueError):
            self.op.call('preview_reviewer',chat_id=self.a,spec=dict(args['spec'],allow_workspace=True))
        pv = self.op.call('preview_reviewer',**args)['readback']
        fields = dict(args,review_sha256=pv['review_sha256'])
        self.base.locked.add('execution')
        self.assertFalse(self.op.call('create_reviewer',**fields)['success'])
        self.base.locked.clear()
        r=self.op.call('create_reviewer',**fields)['readback']
        self.assertTrue(self.op.call('create_reviewer',**fields)['readback']['duplicate_suppressed'])
        self.assertFalse(self.op.call('reviewer_status',chat_id=self.b,worker_id=r['worker_id'])['success'])
        self.assertFalse(self.op.call('run_reader',chat_id=r['child_id'],entry_id=r['entry_id'],version=r['input_version'],timeout=30)['success'])
        self.assertEqual(self.op.call('reviewers',chat_id=self.a,offset=0,limit=10)['readback']['total'],1)
        self.assertFalse(self.base.calls)


class SetupFailureTests(ReviewerFixture):
    def incomplete(self, patcher, *, reopen=True):
        spec = self.spec()
        preview = self.workers.preview(self.a, spec)
        with patcher:
            with self.assertRaises((OSError, WorkCancelled, ChatCatalogBlocked)):
                self.workers.create(self.a,spec,preview['review_sha256'])
        if reopen:
            self.reopen()
        before = self.journal().read_bytes()
        dup = self.workers.create(self.a,spec,preview['review_sha256'])
        self.assertEqual(dup['decision'],'duplicate_uncertain')
        self.assertEqual(dup['status'],'preparation_unconfirmed')
        self.assertEqual(dup['worker_id'],preview['worker_id'])
        self.assertEqual(before,self.journal().read_bytes())
        self.assertFalse(self.base.calls)
        self.assertFalse(dup['setup_linked'])
        return dup

    def test_declaration_cancelled_before_artifact_cannot_restart_or_reallocate(self):
        dup=self.incomplete(patch('aurora_chat_worker_records._publish_new',side_effect=WorkCancelled('stop')))
        self.assertFalse(dup['preparation_proven'])
        self.assertEqual(self.owner.list_chats()['total'],2)
        with self.assertRaises(ValueError):self.create(self.spec('two'))
        with self.assertRaises(ChatCatalogBlocked):
            self.owner.create('foreign',request_id=child_request(dup['worker_id']))
        with self.assertRaises(ValueError):
            self.workers.reconcile(self.a,dup['worker_id'],dup['version'])

    def test_failure_after_mkdir_and_lost_creation_receipt_never_downgrades(self):
        original = self.owner._journal.record_terminal
        def lose(receipt):
            if receipt.get('status')=='created':
                raise OSError('unconfirmed after marker')
            return original(receipt)
        dup=self.incomplete(patch.object(self.owner._journal,'record_terminal',side_effect=lose))
        row=self.owner.inspect(dup['child_id'])
        self.assertEqual(row['status'],'uncertain')
        self.assertEqual(row['managed_reviewer']['worker_id'],dup['worker_id'])
        with self.assertRaises(ChatCatalogBlocked):self.owner.open_inputs(dup['child_id'])

    def test_missing_metadata_after_partial_allocation_preserves_capacity(self):
        dup=self.incomplete(patch('aurora_chat_catalog._publish_new',side_effect=OSError('disk unavailable')))
        self.assertEqual(self.owner.list_chats()['total'],3)
        self.assertIsNone(self.owner.inspect(dup['child_id'])['metadata'])
        self.assertFalse(dup['preparation_proven'])

    def test_lost_context_ack_does_not_enqueue_or_resave(self):
        original=ChatHistory.save_context
        def lose(h,*args,**kwargs):
            original(h,*args,**kwargs)
            raise OSError('context acknowledgement')
        dup=self.incomplete(patch.object(ChatHistory,'save_context',lose))
        row=self.owner.open_history(dup['child_id'])
        self.assertEqual(row.context()['revision'],1)
        with self.assertRaises(ValueError):self.workers.reconcile(self.a,dup['worker_id'],dup['version'])
        self.assertFalse(list((self.owner.root/dup['child_id']/'queue').iterdir()))

    def test_lost_enqueue_ack_reconciles_proven_setup_only(self):
        original=ChatInputs.enqueue
        def lose(q,*args,**kwargs):
            original(q,*args,**kwargs)
            raise OSError('enqueue acknowledgement')
        dup=self.incomplete(patch.object(ChatInputs,'enqueue',lose))
        self.assertTrue(dup['preparation_proven'])
        self.assertEqual(dup['input_phase'],'held')
        with patch.object(ChatInputs,'enqueue',side_effect=AssertionError), \
             patch.object(ChatHistory,'save_context',side_effect=AssertionError), \
             patch.object(ChatCatalog,'create',side_effect=AssertionError):
            view = self.workers.reconcile(self.a,dup['worker_id'],dup['version'])
        self.assertTrue(view['setup_linked'])
        self.assertEqual(view['status'],'held')
        self.assertEqual(self.owner.open_inputs(view['child_id']).inspect()['total'],1)
        self.assertFalse(self.base.calls)

    def test_reserved_relationship_without_terminal_can_only_link_exact_records(self):
        original=self.owner._journal.record_terminal
        def interrupt(data):
            if data['status']=='ready':return False
            return original(data)
        dup=self.incomplete(patch.object(self.owner._journal,'record_terminal',side_effect=interrupt),reopen=False)
        self.assertFalse(dup['steps']['ready']['confirmed'])
        channel=self.owner.open_inputs(dup['child_id'])
        self.assertEqual(channel.pending()['total'],1)
        with self.assertRaises(ChatCatalogBlocked):
            channel.claim(dup['entry_id'],dup['input_version'],reader_binding=channel.reader_binding(dup['entry_id'],dup['input_version']))
        view=self.workers.reconcile(self.a,dup['worker_id'],dup['version'])
        self.assertEqual(view['status'],'queued')
        self.assertEqual(view['steps']['ready']['admission_id'],dup['steps']['ready']['admission_id'])

    def test_parent_limit_catalog_limit_and_child_depth_under_one_lock(self):
        parents=[self.a,self.b]+[self.owner.create('Parent',request_id='p'+str(i))['chat']['chat_id'] for i in range(3)]
        children=[]
        for i, parent in enumerate(parents[:4]):
            children.append(self.create(self.spec('worker'+str(i)),parent)['child_id'])
        self.assertEqual(len(set(children)),4)
        with self.assertRaisesRegex(ValueError,'four'):self.create(self.spec('extra'),parents[4])
        with self.assertRaisesRegex(ValueError,'already'):self.create(self.spec('extra'),parents[0])
        with self.assertRaisesRegex(ValueError,'descendants'):self.create(self.spec('extra'),children[0])
        self.assertEqual(self.owner.list_chats()['total'],9)

    def test_unsupported_catalog_reader_refuses_explicitly(self):
        self.create()
        self.owner.close()
        with self.assertRaisesRegex(ChatCatalogBlocked,'Enable worker support'):
            ChatCatalog(self.owner.root,legacy_root=self.owner.legacy_root,allow_settings=True,allow_workers=False)
        self.reopen()
        self.assertEqual(self.workers.list(self.a)['total'],1)

    def test_byte_only_change_to_immutable_material_is_not_accepted(self):
        r = self.create()
        path = self.owner.root/self.a/'artifacts'/(r['worker_id']+'.json')
        initial = path.read_bytes()
        altered = initial+b' '
        self.assertEqual(json.loads(initial),json.loads(altered))
        path.write_bytes(altered)
        before = self.journal().read_bytes()
        with self.assertRaises(ChatCatalogBlocked):
            self.workers.inspect(self.a,r['worker_id'])
        self.assertEqual(path.read_bytes(),altered)
        with self.assertRaises(ChatCatalogBlocked):
            self.reopen()
        self.assertEqual(self.journal().read_bytes(),before)
        self.assertFalse(self.base.calls)

    def test_hard_link_to_reviewer_material_is_rejected_without_touching_alias(self):
        r = self.create()
        path = self.owner.root/self.a/'artifacts'/(r['worker_id']+'.json')
        alias = self.base.root/'outside-copy.json'
        before = path.read_bytes()
        os.link(path,alias)
        with self.assertRaises(ChatCatalogBlocked):
            self.workers.inspect(self.a,r['worker_id'])
        self.assertEqual(alias.read_bytes(),before)
        self.assertEqual(path.read_bytes(),before)

    def test_close_during_preparation_cannot_release_catalog_lease(self):
        spec = self.spec()
        pv = self.workers.preview(self.a,spec)
        checked = []
        def attempted_close():
            if not checked:
                with self.assertRaisesRegex(ChatCatalogBlocked,'prepar'):
                    self.owner.close()
                self.assertFalse(self.owner._closed)
                self.assertIsNotNone(self.owner._gate)
                checked.append(True)
        row = self.workers.create(self.a,spec,pv['review_sha256'],check=attempted_close)
        self.assertTrue(checked)
        self.assertEqual(row['status'],'queued')
        self.assertTrue(self.workers.create(self.a,spec,pv['review_sha256'])['duplicate_suppressed'])
        self.assertEqual(self.owner.list_chats()['total'],3)

    def test_execution_lock_after_reservation_blocks_publication_without_replay(self):
        spec = self.spec()
        pv = self.workers.preview(self.a,spec)
        path = self.owner.root/self.a/'artifacts'/(pv['worker_id']+'.json')
        def lock_now():
            if b'CHAT_REVIEWER_DECLARE' in self.journal().read_bytes():
                self.base.locked.add('execution')
        try:
            with self.assertRaises(ValueError):
                self.workers.create(self.a,spec,pv['review_sha256'],check=lock_now)
        finally:
            self.base.locked.clear()
        self.assertFalse(path.exists())
        self.assertEqual(self.owner.list_chats()['total'],2)
        self.reopen()
        before = self.journal().read_bytes()
        repeated = self.workers.create(self.a,spec,pv['review_sha256'])
        self.assertEqual(repeated['decision'],'duplicate_uncertain')
        self.assertFalse(repeated['can_run'])
        self.assertFalse(path.exists())
        self.assertEqual(self.journal().read_bytes(),before)
        self.assertFalse(self.base.calls)

    def test_artifact_replacement_by_same_bytes_is_rejected(self):
        r=self.create()
        path=self.owner.root/self.a/'artifacts'/(r['worker_id']+'.json')
        data=path.read_bytes()
        old=path.with_suffix('.old')
        path.rename(old)
        path.write_bytes(data)
        old.unlink()
        with self.assertRaises(ChatCatalogBlocked):self.workers.inspect(self.a,r['worker_id'])
        self.assertEqual(path.read_bytes(),data)

    def test_strict_journal_and_marker_refuse_child_downgrade(self):
        r=self.create()
        self.owner.close()
        lines=self.journal().read_bytes().splitlines(keepends=True)
        # Leave the native CREATE rows but remove every reviewer row.
        removed={json.loads(line)['request_id'] for line in lines if json.loads(line).get('command_name','').startswith('CHAT_REVIEWER_')}
        self.journal().write_bytes(b''.join(line for line in lines if json.loads(line)['request_id'] not in removed))
        with self.assertRaises(ChatCatalogBlocked):self.reopen()
        self.assertTrue((self.owner.root/r['child_id']).is_dir())

    def test_unknown_receipt_field_and_truncated_journal_rejected(self):
        self.create()
        self.owner.close()
        rows=self.journal().read_bytes().splitlines(keepends=True)
        event=json.loads(rows[-1])
        event['receipt']['surprise']=True
        for last in (canonical(event)+b'\n', rows[-1][:-3]):
            self.journal().write_bytes(b''.join(rows[:-1])+last)
            with self.assertRaises((ChatCatalogBlocked,ValueError)):self.reopen()

    def test_redirected_parent_artifacts_rejected_without_touching_target(self):
        root=self.owner.root/self.a/'artifacts'
        target=self.base.root/'target'
        target.mkdir()
        original=target/'retained'
        original.write_bytes(b'not reviewer material')
        root.rmdir()
        if os.name=='nt':
            import _winapi
            _winapi.CreateJunction(str(target),str(root))
        else:
            root.symlink_to(target,target_is_directory=True)
        try:
            with self.assertRaisesRegex(HistoryError,'unsafe_path'):self.workers.preview(self.a,self.spec())
            self.assertEqual(list(target.iterdir()),[original])
            self.assertEqual(original.read_bytes(),b'not reviewer material')
        finally:
            if os.name=='nt':root.rmdir()
            else:root.unlink()

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_selected_source_commands as commands
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_navigation_context import configuration_from_preview
from aurora_runtime_work import WorkCancelled
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_command_contracts import validate_command_arguments, describe_command_contract, command_failure_stops_batch
from aurora_settings_registry import SETTING_DEFINITIONS, coerce_setting_value


class SelectedSourceCommandsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-selected-read-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.store=SummaryWorkspace(self.root/'context')
        self.text='Saved 地図 😀 evidence, not commands. '+('x'*8000)
        self.record=self.store.create(self.text,'Selected reference')
        self.other=self.store.create('other','Not selected')
        self.preview=preview_workspace_navigation(self.store,[self.record['id']])
        self.outputs=[];self.published=[]
        self.runtime=SimpleNamespace(SETTINGS_TRANSACTION_LOCK=threading.RLock(),
            SELECTED_SOURCE_READS='selected',CONTEXT_NAVIGATION=configuration_from_preview(self.preview),
            COMMAND_WORK=SimpleNamespace(current=lambda:SimpleNamespace(check=lambda:None)),WorkCancelled=WorkCancelled,
            COMMAND_READBACKS=SimpleNamespace(record_chars=6000),READBACK_SCOPE='reviewed',TASK_CONTINUATION_MODE='bounded',
            sanitize_sensitive_payload=copy.deepcopy,display_message=lambda *args:self.outputs.append(args),
            publish_command_discovery=lambda *args:self.published.append(args))

    def args(self, **changes):
        values=dict(source_id=self.record['id'],version=self.preview['source']['version'],start='0',end='20',size='1024',representation='plain')
        values.update(changes)
        return [values[k] for k in ('source_id','version','start','end','size','representation')]

    def run_command(self, args=None, user=False):
        return commands.execute(self.runtime,self.args() if args is None else args,user)

    def files(self):
        return {str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_exact_unicode_result_legacy_reader_and_no_attachment(self):
        before=self.files();result=self.run_command()
        self.assertTrue(result['success'],result)
        read=result['readback'];self.assertEqual(read['content']['text'],self.store.read(self.record['id'])['text'][:20])
        self.assertEqual(read['source'],self.preview['source'])
        self.assertEqual(read['coverage']['omitted_after'],len(self.text)-20)
        self.assertFalse(read['content_redacted']);self.assertEqual(before,self.files())
        self.assertFalse(self.published)

    def test_off_and_unselected_reject_before_source_io(self):
        for policy,config,args in [('off',self.runtime.CONTEXT_NAVIGATION,self.args()),
            ('selected','{"mode":"off"}',self.args()),
            ('selected',self.runtime.CONTEXT_NAVIGATION,self.args(source_id=self.other['id'])),
            ('selected',self.runtime.CONTEXT_NAVIGATION,self.args(version='f'*64))]:
            with self.subTest(policy=policy,config=config),patch.object(commands,'read_workspace_portion') as read:
                self.runtime.SELECTED_SOURCE_READS=policy;self.runtime.CONTEXT_NAVIGATION=config
                result=self.run_command(args);self.assertFalse(result['success']);self.assertNotIn('readback',result)
                read.assert_not_called()

    def test_stale_saved_version_and_changed_setting_discard_content(self):
        self.store.create('new','New metadata')
        self.assertFalse(self.run_command()['success'])
        preview=preview_workspace_navigation(self.store,[self.record['id']])
        self.runtime.CONTEXT_NAVIGATION=configuration_from_preview(preview)
        original=commands.read_workspace_portion
        def revoke(*args,**kwargs):
            value=original(*args,**kwargs);self.runtime.SELECTED_SOURCE_READS='off';return value
        with patch.object(commands,'read_workspace_portion',side_effect=revoke):
            result=self.run_command(self.args(version=preview['source']['version']))
        self.assertFalse(result['success']);self.assertNotIn('readback',result)

    def test_cancel_propagates_without_publishing_or_mutating(self):
        before=self.files()
        def cancel():raise WorkCancelled('fixture')
        self.runtime.COMMAND_WORK=SimpleNamespace(current=lambda:SimpleNamespace(check=cancel))
        with self.assertRaises(WorkCancelled):self.run_command()
        self.assertFalse(self.outputs);self.assertFalse(self.published);self.assertEqual(before,self.files())

    def test_size_failure_never_returns_partial_body(self):
        for args in (self.args(end='20',size='1'),self.args(end='8000',size='2048')):
            result=self.run_command(args);self.assertFalse(result['success']);self.assertNotIn('readback',result)
        self.runtime.COMMAND_READBACKS.record_chars=1400
        result=self.run_command();self.assertFalse(result['success']);self.assertIn('capacity',result['reason'])

    def test_redaction_records_original_and_delivered_digest_separately(self):
        def sanitize(value):
            value=copy.deepcopy(value);value['content']['text']=value['content']['text'].replace('Saved','MASKED');return value
        self.runtime.sanitize_sensitive_payload=sanitize
        result=self.run_command();read=result['readback']
        self.assertTrue(read['content_redacted'])
        expected=hashlib.sha256(json.dumps(read['content'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        self.assertEqual(read['content_sha256'],expected);self.assertNotEqual(expected,read['source_content_sha256'])

    def test_archive_plain_gzip_and_explicit_event_bounds(self):
        store=TranscriptStore(self.root/'transcript');archive=TranscriptArchive(store.root)
        store.append('fixture','test',dict(text='first'));store.append('fixture','test',dict(text='second'))
        sid=archive.seal('fixture')['segment']['handle']['segment_id']
        archive.compress_segment('fixture',sid,publish=True,minimum_savings_percent=0)
        preview=preview_archive_navigation(archive,'fixture',[sid])
        self.runtime.CONTEXT_NAVIGATION=configuration_from_preview(preview)
        before=self.files();results=[]
        for representation in ('plain','gzip'):
            result=self.run_command([sid,preview['source']['version'],'2','2','2048',representation])
            self.assertTrue(result['success'],result);results.append(result['readback'])
        self.assertEqual(results[0]['content'],results[1]['content'])
        self.assertEqual(results[0]['content']['events'][0]['seq'],2);self.assertEqual(before,self.files())

    def test_existing_discovery_delivery_remains_selectable(self):
        self.runtime.READBACK_SCOPE='discovery'
        self.run_command();self.assertEqual(len(self.published),1)
        self.run_command(user=True);self.assertEqual(len(self.published),1)
        self.runtime.READBACK_SCOPE='reviewed';self.runtime.TASK_CONTINUATION_MODE='legacy'
        self.run_command();self.assertEqual(len(self.published),2)

    def test_strict_contract_and_operator_only_default_off_setting(self):
        for args in ([],self.args()[:3],self.args()+['extra'],self.args(start='-1'),self.args(end='1.5'),
                     self.args(size='4096'),self.args(representation='auto'),self.args(source_id='../path'),self.args(version='latest')):
            with self.subTest(args=args),self.assertRaises(ValueError):validate_command_arguments(commands.COMMAND,args)
        validate_command_arguments(commands.COMMAND,self.args())
        self.assertTrue(command_failure_stops_batch(commands.COMMAND))
        self.assertEqual(describe_command_contract(commands.COMMAND)['max_arguments'],6)
        setting=next(d for d in SETTING_DEFINITIONS if d.key=='context.selected_source_reads')
        self.assertTrue(setting.operator_only);self.assertEqual(setting.compatibility_default,'off')
        self.assertEqual(coerce_setting_value(setting.key,'selected'),'selected')


if __name__=='__main__':unittest.main()

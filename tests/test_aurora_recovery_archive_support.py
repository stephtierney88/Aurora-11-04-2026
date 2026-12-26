import ast
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_input_recovery import InputRecovery, ARCHIVE_SCHEMA
from aurora_settings_registry import coerce_setting_value, resolve_setting_definition


class ArchiveSupportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='aurora-archive-support-')
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/'recovery.json'
        self.store = InputRecovery(self.path)
        self.addCleanup(self.store.close)
        self.identity = dict(client_id='fixture', request_id='one', message_id='one')
        self.store.admit('retained fixture', self.identity)
        self.original = self.path.read_bytes()

    def test_toggle_preserves_bytes_epoch_and_identity(self):
        epoch = self.store.epoch
        lease = self.store.lease
        for enabled in (True, False, True):
            self.assertEqual(self.store.configure_archive_support(enabled), enabled)
            self.assertEqual(self.path.read_bytes(), self.original)
            self.assertEqual(self.store.epoch, epoch)
            self.assertIs(self.store.lease, lease)
            self.assertFalse(self.store.admit('retained fixture', self.identity))
        self.assertFalse(self.path.with_name(self.path.name+'.archives').exists())

    def test_invalid_boolean_rejects_without_change(self):
        for invalid in (0, 1, 'verified', None, []):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.store.configure_archive_support(invalid)
        self.assertFalse(self.store.allow_archives)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_active_evidence_blocks_change(self):
        self.store.claim([self.identity])
        before = self.path.read_bytes()
        with self.assertRaises(ValueError): self.store.configure_archive_support(True)
        self.assertFalse(self.store.allow_archives)
        self.assertEqual(self.path.read_bytes(), before)

    def test_v3_requires_support_and_reopen_does_not_replay(self):
        row = self.store.snapshot()['entries'][0]
        self.store.act(row['entry_id'], row['version'])
        preview = self.store.compaction_preview(0,100)
        self.store.compact(0,100,preview['version'])
        self.store.configure_archive_support(True)
        preview = self.store.archive_activation_preview(1)
        self.store.activate_archive(1,preview['version'])
        before = self.path.read_bytes()
        with self.assertRaises(ValueError): self.store.configure_archive_support(False)
        self.assertEqual(self.store.schema, ARCHIVE_SCHEMA)
        self.assertTrue(self.store.allow_archives)
        self.assertEqual(self.path.read_bytes(), before)
        self.store.close()
        with self.assertRaises(ValueError): InputRecovery(self.path)
        reopened = InputRecovery(self.path,allow_archives=True)
        self.addCleanup(reopened.close)
        self.assertFalse(reopened.admit('retained fixture',self.identity))
        self.assertEqual(reopened.snapshot()['entries'],[])

    def test_closed_owner_rejects_duplicate_new_input_and_configuration(self):
        self.store.close()
        for action in (self.store.require_open,
                       lambda:self.store.admit('retained fixture',self.identity),
                       lambda:self.store.admit('new',dict(self.identity,request_id='new')),
                       lambda:self.store.configure_archive_support(True)):
            with self.assertRaisesRegex(RuntimeError,'stop/restart'): action()
        self.assertEqual(self.path.read_bytes(),self.original)

    def test_registered_contract_is_operator_only_and_legacy_default(self):
        setting = resolve_setting_definition('conversation.input_recovery_archives')
        self.assertTrue(setting.operator_only)
        self.assertEqual(setting.compatibility_default,'off')
        self.assertEqual(setting.allowed_values,('off','verified'))
        self.assertEqual(setting.apply_timing,'paused_empty_queue')
        with self.assertRaises(ValueError): coerce_setting_value(setting.key,'on')

    def test_runtime_startup_assignments_use_explicit_environment_only(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8-sig'))
        names={'INPUT_RECOVERY_ARCHIVES','INPUT_RECOVERY_ARCHIVES_STARTUP_MODE','INPUT_RECOVERY_ARCHIVES_STARTUP_SOURCE'}
        nodes=[node for node in tree.body if isinstance(node,ast.Assign)
               and any(isinstance(target,ast.Name) and target.id in names for target in node.targets)]
        self.assertEqual(len(nodes),3)
        code=compile(ast.Module(body=nodes,type_ignores=[]),'archive-startup','exec')
        for value in (None,'off','verified','invalid'):
            with self.subTest(value=value),patch.dict(os.environ,{},clear=True):
                if value is not None:os.environ['AURORA_INPUT_RECOVERY_ARCHIVES']=value
                scope=dict(os=os,coerce_setting_value=coerce_setting_value)
                if value=='invalid':
                    with self.assertRaises(ValueError):exec(code,scope)
                    continue
                exec(code,scope)
                self.assertEqual(scope['INPUT_RECOVERY_ARCHIVES'],value or 'off')
                self.assertEqual(scope['INPUT_RECOVERY_ARCHIVES_STARTUP_MODE'],value or 'off')
                self.assertEqual(scope['INPUT_RECOVERY_ARCHIVES_STARTUP_SOURCE'],
                                 'default' if value is None else 'AURORA_INPUT_RECOVERY_ARCHIVES')


if __name__=='__main__':unittest.main()

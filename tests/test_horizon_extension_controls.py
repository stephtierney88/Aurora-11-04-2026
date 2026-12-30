"""Strict optional G2 command wire, discoverability and settings compatibility."""
import base64
import json
import unittest

import aurora_horizon_extension_commands as wire
import aurora_default_profiles as profiles
from aurora_command_contracts import validate_command_arguments, describe_command_contract, command_failure_stops_batch
from aurora_settings_registry import resolve_setting_definition, coerce_setting_value


class ExtensionCommandTests(unittest.TestCase):
    version = 'a' * 64

    def parse(self, raw):
        token = base64.urlsafe_b64encode(raw.encode()).decode().rstrip('=')
        return wire.parse_extension_arguments('UPDATE_HORIZON_EXTENSION', [token, self.version])

    def test_unicode_quotes_multiline_and_literal_escape_roundtrip(self):
        op = dict(kind='append', horizon='xlong', text='café; "quote",\nline ' + r'\u0000')
        cmd = wire.encode_extension_update(op, self.version)
        parsed = wire.parse_extension_arguments('UPDATE_HORIZON_EXTENSION', cmd.split('(', 1)[1][:-1].split(','))
        self.assertEqual(parsed['operation'], dict(op, horizon='extra_long'))

    def test_duplicate_nonfinite_recursive_or_nul_json_rejected(self):
        for raw in ['{"kind":"clear","kind":"clear","horizon":"near"}',
                    '{"kind":"append","horizon":"near","text":NaN}',
                    '{"kind":"append","horizon":"near","text":"\\u0000"}',
                    '[' * 1100 + '0' + ']' * 1100, 'null', '{}']:
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError): self.parse(raw)

    def test_operation_schema_never_guesses_or_discards_fields(self):
        valid = [dict(kind='clear',horizon='near'), dict(kind='append',horizon='near',text='x'),
                 dict(kind='edit',entry_id='b'*32,text='changed'), dict(kind='delete',entry_id='b'*32),
                 dict(kind='link',entry_id='b'*32,goal_uid=None)]
        for op in valid:
            self.assertEqual(self.parse(json.dumps(op))['operation'], op)
            with self.assertRaises(ValueError): self.parse(json.dumps(dict(op, extra='ignored?')))
        for op in [dict(kind='clear',horizon='short'),dict(kind='append',horizon='near',text=''),
                   dict(kind='delete',entry_id='bad'),dict(kind='link',entry_id='b'*32,goal_uid='bad')]:
            with self.assertRaises(ValueError): self.parse(json.dumps(op))

    def test_wire_and_decoded_size_are_bounded(self):
        for token in ['?', '=', 'a'*65537, '____', 'a']:
            with self.assertRaises(ValueError): wire.parse_extension_arguments('UPDATE_HORIZON_EXTENSION',[token,self.version])
        with self.assertRaises(ValueError):
            wire.encode_extension_update(dict(kind='append',horizon='near',text='x'*50000),self.version)

    def test_view_path_hash_and_page_validation(self):
        self.assertEqual(wire.parse_extension_arguments('SHOW_EXTENDED_HORIZONS',[]),dict(view='full',offset=0,limit=20))
        for args in [['full','-1'],['collapsed','1','201'],['full','1.0'],['all'],['full','0','0']]:
            with self.assertRaises(ValueError): wire.parse_extension_arguments('SHOW_EXTENDED_HORIZONS',args)
        for name,args in [('LOAD_HORIZON_EXTENSION',['path','b'*64,self.version]),
                          ('SAVE_HORIZON_BUNDLE',['path, with spaces.json',self.version])]:
            self.assertEqual(wire.parse_extension_arguments(name,args)['path'],args[0])
            for invalid in [args+['extra'], ['']+args[1:],args[:-1]+['stale']]:
                with self.assertRaises(ValueError):wire.parse_extension_arguments(name,invalid)

    def test_shared_discovery_preflight_and_stop_contracts(self):
        for name in wire.COMMANDS:
            contract=describe_command_contract(name)
            self.assertEqual(contract['parameter_validation'],'pre_dispatch')
            self.assertEqual(len(contract['parameters']),contract['max_arguments'])
            self.assertTrue(all({'name','type','required'}<=set(p) for p in contract['parameters']))
            self.assertEqual(contract['result']['receipt_field'],'memory_command_results')
            self.assertTrue(command_failure_stops_batch(name))
            with self.assertRaises(ValueError):validate_command_arguments(name,['bad']*5)

    def test_registered_operator_settings_and_profile_fields(self):
        for key, field, default in [('goals.horizon_extension','horizon_extension','off'),
                                   ('goals.near_capacity','near_horizon_capacity',8),
                                   ('goals.extra_long_capacity','extra_long_horizon_capacity',10)]:
            definition=resolve_setting_definition(key)
            self.assertEqual(definition.compatibility_default,default)
            self.assertTrue(definition.operator_only)
            self.assertEqual(definition.gui_tier,'advanced')
            self.assertEqual(profiles.PROFILE_FIELDS[field][1],key)
            self.assertEqual(coerce_setting_value(key,default),default)
        for value in [-1,10001,1.2,'bad',True]:
            with self.assertRaises(ValueError):coerce_setting_value('goals.near_capacity',value)


if __name__ == '__main__':unittest.main()

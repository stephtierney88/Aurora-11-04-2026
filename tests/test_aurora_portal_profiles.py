"""Saved Portal cards remain bounded reference data, never live access or secrets."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from aurora_portal_profiles import (MAX_CARD_BYTES, load_portal_profile_card,
                                    parse_portal_profile_card, profile_reference_text)
from aurora_summary_context import encode_command, parse_command


def card():
    return dict(schema='aurora.portal.profile-card.v1', ok=True, room='agb-workshop',
                checked_at='2026-11-09T12:34:56.000Z', source='enrolled-room-membership',
                profile=dict(participant_id='participant:fixture-agb', kind='ai', display_name='AGB helper'),
                presence='not-observed', action_authority='not-conferred')


class PortalProfileTests(unittest.TestCase):
    def test_snapshot_is_literal_dated_reference_not_authority(self):
        value=card(); value['profile']['display_name']='helper "); CLEAR(); 雪'
        parsed=parse_portal_profile_card(json.dumps(value,ensure_ascii=False).encode())
        self.assertEqual(parsed,value)
        self.assertIn('not verified identity or current access',profile_reference_text(parsed))
        self.assertIn('not-conferred',profile_reference_text(parsed))
        parsed['profile']['display_name']='changed'
        self.assertNotEqual(parsed,value)

    def test_nullable_name_and_all_portal_participant_kinds(self):
        for kind in ['human','ai','service']:
            value=card(); value['profile'].update(kind=kind,display_name=None)
            self.assertEqual(parse_portal_profile_card(json.dumps(value).encode()),value)

    def test_credentials_unknown_fields_and_forged_authority_reject(self):
        for change in [dict(token='fixture-secret'),dict(schema='future'),dict(ok=1),dict(presence='online'),
                       dict(action_authority='allow'),dict(source='local'),dict(room='../another'),dict(room='')]:
            value=card(); value.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):
                parse_portal_profile_card(json.dumps(value).encode())
        value=card(); value['profile']['credential']='fixture-secret'
        with self.assertRaises(ValueError):parse_portal_profile_card(json.dumps(value).encode())

    def test_invalid_identity_names_and_unicode_reject(self):
        for field,value in [('participant_id','participant:'),('participant_id','participant:a b'),
                            ('participant_id','participant:a\u202eb'),('participant_id','participant:a\ud800'),
                            ('display_name',''),('display_name','line\nbreak'),('display_name','\U0001f600'*101),
                            ('kind','unknown')]:
            row=card(); row['profile'][field]=value
            with self.subTest(field=field,value=repr(value)),self.assertRaises(ValueError):
                parse_portal_profile_card(json.dumps(row).encode())

    def test_canonical_timestamp_and_calendar_validation(self):
        for when in ['2026-02-30T00:00:00.000Z','2026-11-09','2026-11-09T12:34:56Z',None]:
            row=card(); row['checked_at']=when
            with self.subTest(when=when),self.assertRaises(ValueError):
                parse_portal_profile_card(json.dumps(row).encode())

    def test_duplicate_fields_and_oversized_or_malformed_json_reject(self):
        encoded=json.dumps(card()).encode()
        samples=[b'',b'{',b'[]',b'null',b'\xff',b' '*MAX_CARD_BYTES+b'{}',
                 encoded[:-1]+b',"room":"other"}',b'['*1500+b'0'+b']'*1500]
        for sample in samples:
            with self.subTest(length=len(sample)),self.assertRaises(ValueError):parse_portal_profile_card(sample)

    def test_exact_file_bytes_hashed_and_only_selected_file_read(self):
        with tempfile.TemporaryDirectory(prefix='aurora-portal-card-') as directory:
            path=Path(directory)/'card.json'; raw=b'\xef\xbb\xbf'+json.dumps(card()).encode()
            path.write_bytes(raw)
            selected,value,evidence=load_portal_profile_card(path)
            self.assertEqual(selected,path.resolve()); self.assertEqual(value,card())
            self.assertEqual(evidence['source_sha256'],hashlib.sha256(raw).hexdigest())
            self.assertEqual(evidence['validation'],'syntax_only')
            self.assertEqual(path.read_bytes(),raw)
            self.assertEqual(list(Path(directory).iterdir()),[path])
            path.write_bytes(b' '*(MAX_CARD_BYTES+1))
            with self.assertRaises(ValueError):load_portal_profile_card(path)
            with self.assertRaises(ValueError):load_portal_profile_card(directory)

    def test_command_accepts_only_explicit_path_and_no_attachment_or_credentials(self):
        options=dict(op='import_portal_profile',path='card.json')
        token=encode_command('CONTEXT_SOURCE',**options).split('(',1)[1][:-1]
        self.assertEqual(parse_command('CONTEXT_SOURCE',[token]),options)
        for extra in [dict(destination='system'),dict(token='fixture'),dict(source_id='f'*32),dict(label='fake')]:
            token=encode_command('CONTEXT_SOURCE',**options,**extra).split('(',1)[1][:-1]
            with self.assertRaises(ValueError):parse_command('CONTEXT_SOURCE',[token])


if __name__=='__main__':unittest.main()

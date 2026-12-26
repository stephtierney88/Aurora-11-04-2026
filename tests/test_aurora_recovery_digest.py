"""Compatibility boundary for the compiled digest predicate, not a weaker hash check."""
import random
import unittest
from unittest.mock import patch

import aurora_input_recovery as recovery


def legacy_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


class RecoveryDigestTests(unittest.TestCase):
    def assert_parity(self, values):
        for value in values:
            self.assertIs(recovery.is_digest(value), legacy_digest(value), repr(value))

    def test_each_ascii_character_in_each_position(self):
        self.assert_parity('a' * position + chr(character) + 'b' * (63-position)
                           for character in range(128) for position in range(64))

    def test_unicode_digits_letters_surrogates_and_whitespace(self):
        self.assert_parity('f' * position + character + '0' * (63-position)
            for character in ('０', '١', '𝟘', 'ａ', 'Α', 'а', 'é', 'ß', '\u200b', '\u2028',
                              '\u2029', '\ufeff', '\ud800', '\udfff', '\U0001f680', '\u00a0')
            for position in range(64))

    def test_seeded_mixed_inputs(self):
        randomizer = random.Random(178)
        values = []
        for number in range(5000):
            alphabet = '0123456789abcdef' if number % 2 else 'abcdef019AFZ*\n\x00é\ud800'
            values.append(''.join(randomizer.choice(alphabet) for _ in range(randomizer.choice((0, 1, 63, 64, 65)))))
        self.assert_parity(values)

    def test_nonstrings_and_string_subclasses(self):
        class Digest(str):
            pass
        self.assert_parity([None, True, False, 123, 1.2, b'a'*64, bytearray(b'a'*64),
                            ['a']*64, {'a': 64}, set('abc'), Digest('a'*64), Digest('A'*64)])

    def test_short_long_and_nonstrings_reject_without_pattern_work(self):
        with patch.object(recovery, '_DIGEST_PATTERN') as pattern:
            pattern.fullmatch.side_effect = AssertionError('Length/type guard must precede regex')
            self.assert_parity([None, b'a'*64, '', 'a'*63, 'a'*65, 'a'*100000])

    def test_fullmatch_rejects_trailing_newline_and_partial_digest(self):
        self.assert_parity(['a'*64+'\n', 'a'*63+'\n', 'a'*63+'\r', 'a'*62+'\r\n',
                            ' '+ 'a'*63, 'a'*63+' ', 'a'*63+'\x00'])

    def test_generated_identity_and_payload_digests_remain_valid(self):
        for number in range(100):
            digest = recovery.identity_key(dict(client_id='fixture', request_id=str(number), message_id=str(number)))
            self.assertTrue(recovery.is_digest(digest))
            self.assertTrue(recovery.is_digest(recovery.text_digest(f'Unicode fixture {number} é\ud800')))

    def test_invalid_digest_still_blocks_tombstones_and_descriptors(self):
        good = 'a'*64
        for bad in ('A'*64, '0'*63+'\n', '０'*64, 'a'*63+'\ud800', b'a'*64):
            record = dict(text_sha256=good, text_chars=1, phase='cancelled', attempt=1)
            with self.assertRaises(ValueError):recovery.validate_recovery_tombstone(bad, record)
            record['text_sha256'] = bad
            with self.assertRaises(ValueError):recovery.validate_recovery_tombstone(good, record)
            descriptor = dict(schema_version=recovery.ARCHIVE_SEGMENT_SCHEMA, filename=good+'.json',
                              sha256=bad, bytes=1, record_count=1)
            with self.assertRaises(ValueError):recovery.validate_archive_descriptor(descriptor)


if __name__ == '__main__':
    unittest.main()

"""Diff display separates missing newline changes without normalizing source text."""
import unittest
from aurora_chat_edit_applications import preview_diff


class EditDiffTests(unittest.TestCase):
    def test_missing_final_newlines_are_separate_and_explicit(self):
        value=preview_diff('old','new')
        self.assertIn('-old\n\\ No newline at end of file\n+new\n\\ No newline at end of file\n',value)
        self.assertNotIn('-old+new',value)
    def test_crlf_bom_and_unicode_are_not_normalized(self):
        self.assertIn('-\ufeffold\r\n+\ufeffnew\r\n',preview_diff('\ufeffold\r\n','\ufeffnew\r\n'))
        self.assertIn('-a\rb\u2028c\n\\ No newline',preview_diff('a\rb\u2028c','next'))
    def test_newline_add_remove_and_empty_files(self):
        self.assertEqual(preview_diff('',''),'')
        self.assertEqual(preview_diff('same\n','same\n'),'')
        self.assertEqual(preview_diff('x','x\n').count('\\ No newline at end of file'),1)
        self.assertEqual(preview_diff('x\n','x').count('\\ No newline at end of file'),1)
        self.assertIn('+added\n',preview_diff('','added\n'))

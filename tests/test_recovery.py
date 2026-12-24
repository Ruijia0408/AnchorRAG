import json
import unittest
from unittest.mock import Mock, patch

import phrase_rank
import visual_recovery


class EvidenceTests(unittest.TestCase):
    def test_literal_excerpts(self):
        texts = ['A₃B 符号与电荷', 'A₃B 符号与电 荷', 'A³B 符号与电荷', 'A₃B符号与电荷']
        rows = list(enumerate(texts))
        exact = phrase_rank.literal_indices('A3B符号与电荷', rows)
        self.assertEqual(exact, {0,1,3})
        self.assertEqual(phrase_rank.include([2,1,0,3], [2], exact), [2,1,0,3])
        self.assertEqual(phrase_rank.prioritize([2,0,1], exact), [0,1,2])
        self.assertFalse(phrase_rank.literal_indices('温度为123', [(1,'温度为1234')]))
        self.assertFalse(phrase_rank.literal_indices('电荷',rows))

    @patch('visual_recovery.directory_rows',return_value=(b'buffer', 2))
    def test_incomplete_directory(self, detector):
        batch = Mock()
        batch.qwen.return_value = json.dumps({'lines':['第一章 1']})
        self.assertIsNone(visual_recovery.recover(batch,b'raw'))
        batch.qwen.return_value = json.dumps({'lines':['第一章 ... 1','第二章…… 2']})
        self.assertIn('第一章 1', visual_recovery.recover(batch,b'raw'))

    @patch('visual_recovery.directory_rows',return_value=None)
    def test_repetition_and_malformed(self, detector):
        batch = Mock()
        for raw in ['[]','{}','not-json', json.dumps({'lines':['abc'*30]}),json.dumps({'lines':[9]})]:
            batch.qwen.return_value = raw
            self.assertIsNone(visual_recovery.recover(batch,b'raw'))

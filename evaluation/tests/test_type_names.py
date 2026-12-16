"""Unified configuration labels stay distinct across report consumers."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from evaluation.shared.type_names import configuration_key, display_label, type_info


class TypeNamesTests(unittest.TestCase):
    def test_configurations_and_sizes_are_not_pooled(self):
        case = dict(family='graph_coloring', configuration_id='planted', size=8)
        key = configuration_key(case)
        self.assertNotEqual(key, configuration_key(dict(case, size=16)))
        self.assertNotEqual(key, configuration_key(dict(case, configuration_id='random')))
        self.assertEqual(display_label(*key), type_info(case)['type_label'])
        self.assertEqual(key, ('graph_coloring', 'planted/n=8'))

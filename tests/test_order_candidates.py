# -*- coding: utf-8 -*-
"""T4 (Б1): тести на tools/comfy.py :: order_candidates.

Ловить те, на чому ламається наївне сортування: lexicographic переверне порядок
вузлів «6» і «10», а мішаний ключ int/str у Python дає TypeError.

Мережi не буде: order_candidates — чиста функцiя, iмпорт модуля запитів не робить
(requests iмпортується, але виклики лише всерединi функцiй).
"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


comfy = _load("comfy_under_test", "tools/comfy.py")


def ids(pairs):
    return [p[0] for p in pairs]


class TestOrderCandidatesNumeric(unittest.TestCase):
    def test_ten_sorts_after_six_not_before(self):
        pairs = [("10", {"filename": "b.mp4"}), ("6", {"filename": "a.mp4"})]
        self.assertEqual(ids(comfy.order_candidates(pairs)), ["6", "10"])

    def test_numeric_order_is_by_number(self):
        pairs = [(str(n), {"filename": f"f{n}.mp4"}) for n in (100, 2, 75, 9, 10)]
        self.assertEqual(ids(comfy.order_candidates(pairs)),
                       ["2", "9", "10", "75", "100"])


class TestOrderCandidatesMixed(unittest.TestCase):
    def test_mixed_numeric_and_non_numeric_does_not_raise(self):
        # наївний key=int(...) тут дає TypeError; наш кортежний ключ — ні
        pairs = [("ra_audio", {"filename": "x.wav"}), ("10", {"filename": "b.mp4"}),
                 ("6", {"filename": "a.mp4"})]
        out = comfy.order_candidates(pairs)
        self.assertEqual(ids(out), ["6", "10", "ra_audio"])

    def test_non_numeric_between_themselves_lexicographic(self):
        pairs = [("s0_276", {}), ("ra_vaevae", {}), ("ra_audio", {})]
        self.assertEqual(ids(comfy.order_candidates(pairs)),
                       ["ra_audio", "ra_vaevae", "s0_276"])


class TestOrderCandidatesStability(unittest.TestCase):
    def test_order_inside_one_node_is_preserved(self):
        pairs = [("75", {"filename": "second.mp4"}), ("75", {"filename": "first.mp4"})]
        out = comfy.order_candidates(pairs)
        self.assertEqual([p[1]["filename"] for p in out], ["second.mp4", "first.mp4"])

    def test_single_candidate_unchanged(self):
        pairs = [("75", {"filename": "only.mp4"})]
        self.assertEqual(comfy.order_candidates(pairs), pairs)

    def test_empty(self):
        self.assertEqual(comfy.order_candidates([]), [])


if __name__ == "__main__":
    unittest.main()

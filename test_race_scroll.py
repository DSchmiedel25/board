"""Offline regression checks: python -m unittest test_race_scroll."""
import unittest
from unittest.mock import patch
import tempfile
import board
import nascar
import pixoomodern

class RaceScrollTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(board.pixoohome, 'theme', lambda *a: None)       # no lights today
        p.start()
        self.addCleanup(p.stop)

    def data(self, state, count=40):
        doc = {'events': [{'name': 'Race at IOWA', 'status': {'type': {'state': state}},
                'competitions': [{'competitors': [
                    {'order': i, 'athlete': {'shortName': f'D. DRIVER{i}'}}
                    for i in range(count, 0, -1)]}]}]}
        return {'nascar': {'field': nascar.field(doc), 'podium': nascar.podium(doc)}}

    def test_live_and_finished_full_field(self):
        for state in ('in', 'post', 'pre'):
            wx = self.data(state)
            rows, info = board.race_order(wx['nascar'])
            self.assertEqual(len(rows), 40)
            self.assertEqual([r[0] for r in rows], [str(i) for i in range(1, 41)])
            self.assertTrue(pixoomodern.moves(board, 'podium', wx))
            field = lambda phase=0: board.SCREENS["podium"]({}, {}, wx, {}, phase=phase)
            first, later = field(), field(54)
            top = pixoomodern.FIELD_TOP
            self.assertEqual(first.size, (64, 64))
            self.assertEqual(first.crop((0, 0, 64, top)).tobytes(), later.crop((0, 0, 64, top)).tobytes())
            self.assertNotEqual(first.crop((0, top, 64, 64)).tobytes(), later.crop((0, top, 64, 64)).tobytes())
            end = board.order_span(rows) * board.ORDER_STEP * board.MARQUEE_PX
            self.assertEqual(first.tobytes(), field(end).tobytes())
            # Every position is a row of its own, so all forty go by.
            seen = {field(i * pixoomodern.FIELD_ROW * board.MARQUEE_PX).tobytes() for i in range(40)}
            self.assertEqual(len(seen), 40)

    def test_legacy_and_empty(self):
        wx = {'nascar': {'podium': {'top': [('1', 'BELL'), ('2', 'GIBBS'), ('3', 'BLANEY')]}}}
        self.assertFalse(pixoomodern.moves(board, 'podium', wx))
        board.SCREENS['podium']({}, {}, wx, {}, phase=0)
        board.SCREENS['podium']({}, {}, {}, {}, phase=0)

    def test_race_night_includes_order(self):
        with patch.object(board, "is_race_night", return_value=True):
            self.assertIn("podium", dict(board.rotation()))

    def test_saved_full_results(self):
        nc = self.data('post')['nascar']
        with tempfile.TemporaryDirectory() as path, patch.object(board, 'DATA_DIR', path):
            board.keep_podium(nc)
            restored = board.keep_podium({})
            self.assertEqual(restored['field'], nc['field'])

if __name__ == '__main__':
    unittest.main()

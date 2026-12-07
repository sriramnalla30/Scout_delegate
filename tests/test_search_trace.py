"""Every place a search found goes into the Langfuse trace of the turn that found it, so the evals can check a reply against all of
the places, also for chats on the deployed app (whose saved searches are not on this computer). Offline: no model, no network.

    python -m unittest tests.test_search_trace -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, coordinator, observability, searches  # noqa: E402
from tests.test_search import ARGS, raw_place  # noqa: E402


class FakeSpan:
    def __init__(self):
        self.events = []

    def start_observation(self, **kwargs):
        self.events.append(kwargs)


def traced_turn():
    with mock.patch.object(observability, 'get_langfuse', lambda: None):
        turn = observability.start_turn('abcdefgh12345678', 'Turn 1', 'hi')
    turn._span = FakeSpan()
    return turn


class SearchData(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(config, 'DATA_DIR', Path(self.folder.name))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.folder.cleanup()

    def search(self, raws, **args):
        with mock.patch.object(searches.gmaps, 'run', lambda a: {'places': raws, 'elapsed_ms': 900}):
            return searches.perform(**{**ARGS, **args})['search_id']

    def test_a_search_is_logged_once_with_every_place_it_found(self):
        found = self.search([raw_place(f'Gym {n}') for n in range(1, 8)])
        turn = traced_turn()
        turn.search_data(found)
        turn.search_data(found)  # the same search again in the same turn: logged once
        self.assertEqual(len(turn._span.events), 1)
        event = turn._span.events[0]
        self.assertEqual(event['as_type'], 'event')
        self.assertEqual(event['input'], {'search_id': found, 'query': ARGS['query'], 'count': 7})
        for n in range(1, 8):  # not only the best three the trace had before
            self.assertIn(f'Gym {n}', event['output'])
        self.assertIn('phone', event['output'])

    def test_a_search_around_the_persons_position_logs_no_coordinates_and_no_distances(self):
        found = self.search([raw_place('Near One'), raw_place('Near Two', latitude=12.95, longtitude=77.63)], pin='device',
                            query='gyms near me')
        turn = traced_turn()
        turn.search_data(found)
        text = turn._span.events[0]['output']
        self.assertIn('Near One', text)
        for secret in ('12.93', '77.62', '12.95', '77.63', ' km', ' m |'):
            self.assertNotIn(secret, text)

    def test_tracing_off_an_unknown_search_or_no_id_logs_nothing_and_never_fails(self):
        with mock.patch.object(observability, 'get_langfuse', lambda: None):
            off = observability.start_turn('abcdefgh12345678', 'Turn 1', 'hi')
        off.search_data(self.search([raw_place('A')]))  # tracing off: nothing to log to
        turn = traced_turn()
        turn.search_data('s000000000000')
        turn.search_data(None)
        self.assertEqual(turn._span.events, [])


class FoundIds(unittest.TestCase):
    def test_the_search_the_scout_reports_and_every_other_search_it_saved(self):
        result = {'status': 'ready', 'search': {'id': 'sa'}, 'saved': [{'id': 'sb'}, {'id': 'sa'}]}
        self.assertEqual(coordinator.found_searches(result), ['sa', 'sb'])

    def test_a_report_without_a_search_has_none(self):
        self.assertEqual(coordinator.found_searches({'status': 'needs_input', 'question': 'Which city?'}), [])
        self.assertEqual(coordinator.found_searches(None), [])


if __name__ == '__main__':
    unittest.main()

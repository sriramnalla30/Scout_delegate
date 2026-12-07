"""Offline tests for the Coordinator's own Groq key: its calls are counted on a different key from the Scout's, the Answer agent's and
the Visualization agent's, so the two do not share one 8,000-tokens-a-minute limit. Fake keys: nothing is sent.

    python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_llm import FakeRequest, limited  # noqa: E402

from app import answer_agent, coordinator, llm, scout_agent, visual_agent  # noqa: E402


def key_of(model) -> str:
    return model.groq_api_key.get_secret_value()


class WhichKey(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.multiple(llm.config, GROQ_API_KEY='main-key', GROQ_API_KEY_BACKUP='', GROQ_API_KEY_COORDINATOR='coordinator-key')
        patch.start()
        self.addCleanup(patch.stop)

    def models_built(self, module, build):
        with mock.patch.object(module, 'create_agent') as create:
            build.__wrapped__()
        return create.call_args.args[0]

    def test_a_call_can_name_its_key(self):
        self.assertEqual(key_of(llm.get_llm('x', key='some-key')), 'some-key')
        self.assertEqual(key_of(llm.get_llm('x')), 'main-key')

    def test_the_coordinator_uses_its_own_key(self):
        self.assertEqual(key_of(self.models_built(coordinator, coordinator.get_coordinator)), 'coordinator-key')

    def test_the_other_agents_keep_the_main_key(self):
        for module, build in ((scout_agent, scout_agent.get_scout_agent), (answer_agent, answer_agent.get_answer_agent)):
            self.assertEqual(key_of(self.models_built(module, build)), 'main-key', module.__name__)
        self.assertEqual(key_of(visual_agent.get_llm('Visualization agent: model call')), 'main-key')

    def test_without_its_own_key_the_coordinator_uses_the_main_key(self):
        with mock.patch.object(llm.config, 'GROQ_API_KEY_COORDINATOR', ''):
            self.assertEqual(key_of(self.models_built(coordinator, coordinator.get_coordinator)), 'main-key')

    def test_no_key_at_all_is_still_an_error(self):
        with mock.patch.multiple(llm.config, GROQ_API_KEY='', GROQ_API_KEY_COORDINATOR=''), self.assertRaises(RuntimeError):
            llm.get_llm('x')


class RestingKeys(unittest.TestCase):
    """A key that is refused rests on its own: the other agents' key is not marked as used up."""

    def setUp(self):
        self.now = 1000.0
        for patch in (mock.patch.multiple(llm.config, GROQ_API_KEY='main-key', GROQ_API_KEY_BACKUP='backup-key', GROQ_API_KEY_COORDINATOR='coordinator-key'),
                      mock.patch.object(llm, '_rests_until', {}), mock.patch.object(llm.time, 'monotonic', lambda: self.now)):
            patch.start()
            self.addCleanup(patch.stop)
        self.used = []

    def call(self, name, failing=()):
        key = 'coordinator-key' if name == 'Coordinator' else 'main-key'

        def handler(request):
            self.used.append(key_of(request.model))
            if key_of(request.model) in failing:
                raise limited()
            return key_of(request.model)
        return llm.backup_key().wrap_model_call(FakeRequest(llm.get_llm(f'{name}: model call', key=key)), handler)

    def test_a_refused_coordinator_key_does_not_move_the_scout_to_the_backup(self):
        self.call('Coordinator', failing=('coordinator-key',))
        self.used.clear()
        self.assertEqual(self.call('Scout agent'), 'main-key')
        self.assertEqual(self.used, ['main-key'])

    def test_a_refused_main_key_does_not_move_the_coordinator_to_the_backup(self):
        self.call('Scout agent', failing=('main-key',))
        self.used.clear()
        self.assertEqual(self.call('Coordinator'), 'coordinator-key')
        self.assertEqual(self.used, ['coordinator-key'])

    def test_the_resting_coordinator_key_goes_straight_to_the_backup_then_comes_back(self):
        self.call('Coordinator', failing=('coordinator-key',))
        self.used.clear()
        self.now += 119
        self.call('Coordinator')
        self.now += 2
        self.call('Coordinator')
        self.assertEqual(self.used, ['backup-key', 'coordinator-key'])


if __name__ == '__main__':
    unittest.main()

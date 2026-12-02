"""Offline tests for the step right after an answer (the person's, to ask_user, or the browser's, to ask_browser): it goes to the scout
agent. A coordinator model that asks the browser, or asks the person again, at that step is overruled, because only a scout report may
call for a question. No model calls, no network.

    python -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from langchain.agents.middleware import ModelResponse  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from app import config, coordinator, observability, scout_agent  # noqa: E402
from test_empty_reply import EMPTY, Scripted, call  # noqa: E402

QUESTION = 'Should I search near you, or in a particular area and city?'
REQUEST = 'I want to buy lighting for my house, where to go'


class WholeTurn(unittest.TestCase):
    """The real coordinator graph, tools and middleware, with a scripted coordinator model and scripted scout reports."""

    def run_chat(self, *after_the_answer):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        model = Scripted(script=[call('scout_agent', request=f'{REQUEST}.'), call('ask_user', question=QUESTION),
                                 *after_the_answer, call('ask_browser')], efforts=[])
        reports = [scout_agent.Report(status='needs_input', business_type='lighting', missing=['area', 'city'], question=QUESTION),
                   scout_agent.Report(status='needs_input', business_type='lighting', missing=['location'])]
        self.inputs = []  # what the scout agent was given

        def stream(state, **kwargs):
            self.inputs.append(state['messages'][0]['content'])
            return iter([{'messages': [], 'structured_response': reports.pop(0)}])

        for patch in (mock.patch.object(config, 'DATA_DIR', Path(folder.name)),
                      mock.patch.object(observability, 'get_langfuse', lambda: None),
                      mock.patch.object(coordinator, 'get_llm', return_value=model),
                      mock.patch.object(coordinator, 'get_checkpointer', return_value=InMemorySaver()),
                      mock.patch.object(scout_agent, 'get_scout_agent', return_value=mock.Mock(stream=stream))):
            patch.start()
            self.addCleanup(patch.stop)
        coordinator.get_coordinator.cache_clear()
        self.addCleanup(coordinator.get_coordinator.cache_clear)
        thread = f'after{id(model)}'
        self.assertEqual(list(coordinator.stream_events(thread, REQUEST))[-1], {'type': 'done', 'waiting': True})
        return list(coordinator.stream_events(thread, 'use my location'))

    def check_handed_to_the_scout(self, events):
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['scout_agent', 'ask_browser'])
        self.assertEqual(self.inputs[1], f"Request: {REQUEST}. Answer: use my location\nThe person's own words: {REQUEST}")
        self.assertEqual([e['type'] for e in events][-2:], ['browser', 'done'])  # the scout asked for the location, so the browser is asked
        self.assertNotIn('interrupt', [e['type'] for e in events])

    def test_a_browser_request_straight_after_the_answer_goes_to_the_scout_first(self):
        self.check_handed_to_the_scout(self.run_chat(call('ask_browser')))

    def test_asking_the_person_again_goes_to_the_scout_instead(self):
        """The real failure: an empty reply, then the same question asked again, and the scout never saw "use my location"."""
        self.check_handed_to_the_scout(self.run_chat(EMPTY(), call('ask_user', question='Which city and area?')))


class AfterTheBrowserAnswer(WholeTurn):
    """The browser's answer is an answer too: the step after it belongs to the scout agent."""

    def run_chat(self, *after_the_answer):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        model = Scripted(script=[call('scout_agent', request='gyms near me'), call('ask_browser'), *after_the_answer, call('ask_user', question=QUESTION)], efforts=[])
        reports = [scout_agent.Report(status='needs_input', business_type='gyms', missing=['location']),
                   scout_agent.Report(status='needs_input', business_type='gyms', missing=['area', 'city'], question=QUESTION)]
        self.inputs = []

        def stream(state, **kwargs):
            self.inputs.append(state['messages'][0]['content'])
            return iter([{'messages': [], 'structured_response': reports.pop(0)}])

        for patch in (mock.patch.object(config, 'DATA_DIR', Path(folder.name)),
                      mock.patch.object(observability, 'get_langfuse', lambda: None),
                      mock.patch.object(coordinator, 'get_llm', return_value=model),
                      mock.patch.object(coordinator, 'get_checkpointer', return_value=InMemorySaver()),
                      mock.patch.object(scout_agent, 'get_scout_agent', return_value=mock.Mock(stream=stream))):
            patch.start()
            self.addCleanup(patch.stop)
        coordinator.get_coordinator.cache_clear()
        self.addCleanup(coordinator.get_coordinator.cache_clear)
        thread = f'browser{id(model)}'
        self.assertEqual([e['type'] for e in coordinator.stream_events(thread, 'gyms near me')][-2:], ['browser', 'done'])
        return list(coordinator.stream_events(thread, '', position_error='denied'))

    def check_handed_to_the_scout(self, events):
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['scout_agent', 'ask_user'])
        self.assertIn('gyms near me', self.inputs[1])
        self.assertIn('Position not available: the person blocked location access.', self.inputs[1])
        self.assertEqual([e['question'] for e in events if e['type'] == 'interrupt'], [QUESTION])  # the scout's words, not the model's own

    def test_a_browser_request_straight_after_the_answer_goes_to_the_scout_first(self):
        """The same swap when the model asks the browser a second time."""
        self.check_handed_to_the_scout(self.run_chat(call('ask_browser')))

    def test_asking_the_person_again_goes_to_the_scout_instead(self):
        """The real failure (1 December): the location was blocked and the coordinator asked its own question."""
        self.check_handed_to_the_scout(self.run_chat(call('ask_user', question='Please tell me the city or area you are looking for gyms in?')))


class LeftAlone(unittest.TestCase):
    def replies(self, last, reply):
        messages = [HumanMessage(REQUEST), call('scout_agent', request=REQUEST), last]
        response = ModelResponse(result=[reply])
        out = coordinator.AnswerGoesToScout().wrap_model_call(mock.Mock(messages=messages), lambda request: response)
        return out is response

    def answered(self):
        return ToolMessage('use my location', name='ask_user', tool_call_id='x')

    def test_a_question_about_found_places_and_a_reply_in_words_stay(self):
        self.assertTrue(self.replies(self.answered(), call('answer_agent', question='which is open?')))
        self.assertTrue(self.replies(self.answered(), AIMessage('All right, I have dropped that search.')))
        self.assertTrue(self.replies(self.answered(), call('scout_agent', request=f'{REQUEST} near me')))

    def test_after_a_browser_answer_a_call_to_the_scout_and_a_reply_in_words_stay(self):
        answered = ToolMessage('The person typed instead: never mind.', name='ask_browser', tool_call_id='x')
        self.assertTrue(self.replies(answered, AIMessage('All right, I have dropped that search.')))
        self.assertTrue(self.replies(answered, call('scout_agent', request=f'{REQUEST} The person typed instead: never mind.')))

    def test_a_question_after_a_scout_report_stays(self):
        report = ToolMessage('{"status": "needs_input", "missing": ["location"]}', name='scout_agent', tool_call_id='x')
        self.assertTrue(self.replies(report, call('ask_browser')))
        self.assertTrue(self.replies(report, call('ask_user', question=QUESTION)))


if __name__ == '__main__':
    unittest.main()

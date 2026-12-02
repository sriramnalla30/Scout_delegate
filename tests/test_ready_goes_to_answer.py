"""Offline tests for "search, then answer": the scout agent says in its report (ask_about) which question about the places the
search cannot settle, and the code hands that question to the answer agent as soon as the report is ready. The coordinator's
model is not asked at that step. No model calls, no network.

    python -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from langchain.agents.middleware import ModelResponse  # noqa: E402
from langchain.agents.structured_output import ToolStrategy  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from app import answer_agent, config, coordinator, observability, scout_agent, visual_agent  # noqa: E402
from app.location import HELD, NOT_ASKED  # noqa: E402
from app.scout_agent import GmapsArgs, Report, complete, finalize, rescue  # noqa: E402
from test_empty_reply import Scripted, call  # noqa: E402
from test_report_safety import ARGS, FIRST, LAT, LNG, FakeScout, geocoded, ran, rate_limited, searched  # noqa: E402

QUESTION = 'Which of these gyms in Koramangala Bangalore have parking?'


def ready(**fields):
    base = {'status': 'ready', 'business_type': 'gyms', 'area': 'Koramangala', 'city': 'Bangalore', 'args': GmapsArgs(**ARGS),
            'ask_about': QUESTION}
    return Report(**{**base, **fields})


def reported(call_id='r1', **args):
    """A Report call the scout model wrote, as it stands in the scout's messages."""
    return [AIMessage(content='', tool_calls=[{'name': 'Report', 'args': {'status': 'ready', **args}, 'id': call_id}]),
            ToolMessage(content='Returning structured response', name='Report', tool_call_id=call_id)]


class TheField(unittest.TestCase):
    def test_it_is_null_unless_the_scout_writes_it(self):
        self.assertIsNone(Report(status='ready').ask_about)

    def test_the_schema_groq_receives_allows_null_and_says_what_it_is_for(self):
        field = ToolStrategy(Report).schema_specs[0].json_schema['properties']['ask_about']
        self.assertIn({'type': 'null'}, field.get('anyOf', []))
        self.assertIn('a list search cannot settle', field['description'])


class FinalizeKeepsIt(unittest.TestCase):
    def test_a_named_place_ready_or_still_missing_something(self):
        self.assertEqual(finalize(ready())['ask_about'], QUESTION)
        report = finalize(ready(status='needs_input', city=None, missing=['city'], args=None))
        self.assertEqual((report['status'], report['ask_about']), ('needs_input', QUESTION))

    def test_a_near_me_request_before_and_after_the_position(self):
        near = ready(area=None, city=None, use_device_location=True, args=GmapsArgs(query='gyms'))
        held = finalize(near, HELD)
        self.assertEqual((held['status'], held['ask_about']), ('ready', QUESTION))
        asked = finalize(near, NOT_ASKED)
        self.assertEqual((asked['missing'], asked['ask_about']), (['location'], QUESTION))


class CompleteKeepsIt(unittest.TestCase):
    def test_after_the_search_the_model_ran(self):
        report = complete(finalize(ready()), [*geocoded(), *searched(ran())])
        self.assertEqual((report['status'], report['search']['id'], report['ask_about']), ('ready', FIRST, QUESTION))

    def test_after_a_search_around_the_person(self):
        near = finalize(ready(area=None, city=None, use_device_location=True, args=GmapsArgs(query='gyms')), HELD)
        around = ran(query='gyms', pin='device')
        with mock.patch.object(scout_agent.searches, 'perform', return_value=around):
            report = complete(near, [], device={'lat': LAT, 'lng': LNG})
        self.assertEqual((report['status'], report['ask_about']), ('ready', QUESTION))


class RescueKeepsIt(unittest.TestCase):
    """The report the code builds when the scout model could not write (or finish) its own."""

    def test_the_question_and_the_business_type_come_from_the_newest_report_the_model_wrote(self):
        out = rescue([*geocoded(), *searched(ran()), *reported(business_type='gym', ask_about='an older question'),
                      *reported('r2', business_type='fitness centres', ask_about=QUESTION)])  # the search text says "gyms": the report must win
        self.assertEqual((out['ask_about'], out['business_type']), (QUESTION, 'fitness centres'))

    def test_the_newest_report_wins_even_when_it_asks_nothing(self):
        out = rescue([*geocoded(), *searched(ran()), *reported(ask_about=QUESTION), *reported('r2', ask_about=None)])
        self.assertIsNone(out['ask_about'])

    def test_a_value_that_is_not_text_is_ignored(self):
        out = rescue([*geocoded(), *searched(ran()), *reported(business_type=['gyms'], ask_about=7)])
        self.assertEqual((out['ask_about'], out['business_type']), (None, 'gyms'))

    def test_with_no_report_the_business_type_is_read_from_the_search_the_model_ran(self):
        """The real failure: the report call was rate-limited, and the report the person got had no business type."""
        out = rescue([*geocoded(), *searched(ran())])
        self.assertEqual((out['business_type'], out['area'], out['city']), ('gyms', 'Koramangala', 'Bangalore'))
        self.assertIsNone(out['ask_about'])  # the model never said what it was, so it stays unknown

    def test_a_search_text_in_another_form_gives_no_business_type(self):
        for query in ('gyms near Koramangala', 'Koramangala Bangalore gyms', 'in Koramangala Bangalore'):
            with self.subTest(query):
                self.assertIsNone(rescue([*geocoded(), *searched(ran(query=query))])['business_type'])

    def test_without_the_geocode_call_there_is_no_business_type_to_read(self):
        self.assertIsNone(rescue(searched(ran()))['business_type'])

    def test_the_tool_result_after_a_failed_check_keeps_both(self):
        scout = FakeScout([*geocoded(), *searched(ran()), *reported(business_type='gyms', ask_about=QUESTION)], error=rate_limited())
        with mock.patch.object(scout_agent, 'get_scout_agent', return_value=scout), \
                mock.patch('app.tools.get_stream_writer', return_value=lambda event: None), self.assertLogs('scout.tools', 'WARNING'):
            from app import tools
            result = tools.scout_agent.invoke({'request': 'gyms in Koramangala Bangalore that have parking'})
        self.assertEqual((result['status'], result['ask_about'], result['business_type']), ('ready', QUESTION, 'gyms'))


class PlaceholdersAreNull(unittest.TestCase):
    """A model that writes the word for "nothing" in a nullable text field must not send that word to the answer agent."""

    PLACEHOLDERS = ('', ' ', 'null', 'None', ' NULL ', 'none', 'n/a', 'N/A', 'na', 'NA', '-', ' - ')

    def test_finalize_turns_them_into_null(self):
        for text in self.PLACEHOLDERS:
            for report in (ready(ask_about=text), ready(status='needs_input', city=None, missing=['city'], args=None, ask_about=text)):
                with self.subTest(repr(text), status=report.status):
                    self.assertIsNone(finalize(report)['ask_about'])

    def test_a_real_question_is_kept_whatever_words_it_holds(self):
        for text in (QUESTION, 'None of these have parking, do any?', 'Which of these gyms is n/a on Sunday?'):
            with self.subTest(text):
                self.assertEqual(finalize(ready(ask_about=text))['ask_about'], text)

    def test_the_report_the_code_builds_after_a_failure_does_the_same(self):
        for text in self.PLACEHOLDERS:
            with self.subTest(repr(text)):
                self.assertIsNone(rescue([*geocoded(), *searched(ran()), *reported(ask_about=text)])['ask_about'])

    def test_such_a_report_goes_to_the_model_not_to_the_answer_agent(self):
        for text in ('null', 'N/A', '-'):
            with self.subTest(text):
                report = complete(finalize(ready(ask_about=text)), [*geocoded(), *searched(ran())])
                self.assertEqual(report['status'], 'ready')
                message = ToolMessage(json.dumps(report), name='scout_agent', tool_call_id='x')
                self.assertIsNone(coordinator._left_to_answer([HumanMessage('gyms'), message]))


def scout_result(**fields):
    report = {'status': 'ready', 'ask_about': QUESTION, 'search': {'id': FIRST, 'count': 20}, **fields}
    return ToolMessage(json.dumps(report), name='scout_agent', tool_call_id='x')


class TheMiddleware(unittest.TestCase):
    def run_it(self, *last):
        asked = []
        response = ModelResponse(result=[AIMessage('the model speaking')])

        def handler(request):
            asked.append(request)
            return response
        messages = [HumanMessage('gyms'), call('scout_agent', request='gyms'), *last]
        out = coordinator.ReadyGoesToAnswer().wrap_model_call(mock.Mock(messages=messages), handler)
        return out, bool(asked)

    def test_a_ready_report_with_a_question_goes_to_the_answer_agent_without_the_model(self):
        out, model_asked = self.run_it(scout_result())
        self.assertFalse(model_asked)
        [message] = out.result
        self.assertEqual(message.content, '')
        self.assertEqual([(c['name'], c['args']) for c in message.tool_calls],
                         [('answer_agent', {'question': QUESTION, 'search_ids': [FIRST]})])
        self.assertTrue(message.tool_calls[0]['id'])

    def test_otherwise_the_model_is_asked_as_usual(self):
        others = {'no question': scout_result(ask_about=None), 'an empty question': scout_result(ask_about=''),
                  'a blank question': scout_result(ask_about='  '), 'a question that is not text': scout_result(ask_about=True),
                  'no field': ToolMessage(json.dumps({'status': 'ready', 'search': {'id': FIRST}}), name='scout_agent', tool_call_id='x'),
                  'no search': scout_result(search=None), 'a search with no id': scout_result(search={'error': 'timeout'}),
                  'needs input': scout_result(status='needs_input'), 'failed': scout_result(status='failed'),
                  'not a report': ToolMessage('boom', name='scout_agent', tool_call_id='x'),
                  'another tool': ToolMessage(scout_result().content, name='answer_agent', tool_call_id='x'),
                  'a message from the person': HumanMessage('which is open?')}
        for name, last in others.items():
            with self.subTest(name):
                out, model_asked = self.run_it(last)
                self.assertTrue(model_asked)
                self.assertEqual(out.result[0].content, 'the model speaking')

    def test_no_messages_at_all(self):
        response = ModelResponse(result=[AIMessage('hi')])
        self.assertIs(coordinator.ReadyGoesToAnswer().wrap_model_call(mock.Mock(messages=[]), lambda request: response), response)


class WholeTurn(unittest.TestCase):
    """The real coordinator graph, tools and middleware, with a scripted coordinator model, scout report and answer agent."""

    ANSWER = 'Two of these gyms list parking.'

    def start(self, script, reports):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.model = Scripted(script=list(script), efforts=[])
        reports, self.answered = list(reports), []

        def stream(state, **kwargs):
            return iter([{'messages': [HumanMessage('gyms'), *geocoded(), *searched(ran())], 'structured_response': reports.pop(0)}])

        def answer(question, messages, search_ids=None, screen=None, **kwargs):
            self.answered.append((question, search_ids))
            return {'status': 'answered', 'answer': self.ANSWER, 'searches': [{'id': FIRST, 'query': ARGS['query'], 'count': 20}]}

        for patch in (mock.patch.object(config, 'DATA_DIR', Path(folder.name)),
                      mock.patch.object(observability, 'get_langfuse', lambda: None),
                      mock.patch.object(coordinator, 'get_llm', return_value=self.model),
                      mock.patch.object(coordinator, 'get_checkpointer', return_value=InMemorySaver()),
                      mock.patch.object(scout_agent, 'get_scout_agent', return_value=mock.Mock(stream=stream)),
                      mock.patch.object(answer_agent, 'answer', answer),
                      mock.patch.object(visual_agent, 'view_for', return_value=None)):
            patch.start()
            self.addCleanup(patch.stop)
        coordinator.get_coordinator.cache_clear()
        self.addCleanup(coordinator.get_coordinator.cache_clear)
        return f'ready{id(self.model)}'

    def test_the_person_gets_the_answer_agents_reply_and_the_model_decides_only_once(self):
        thread = self.start([call('scout_agent', request='gyms in Koramangala Bangalore that have parking')], [ready()])
        events = list(coordinator.stream_events(thread, 'gyms in Koramangala Bangalore that have parking'))
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['scout_agent', 'answer_agent'])
        self.assertEqual(self.answered, [(QUESTION, [FIRST])])
        self.assertEqual([e['text'] for e in events if e['type'] == 'message'], [self.ANSWER])
        self.assertEqual(events[-1], {'type': 'done', 'waiting': False})
        self.assertEqual(len(self.model.efforts), 1)

    def test_without_a_question_the_model_writes_the_reply(self):
        thread = self.start([call('scout_agent', request='gyms in Koramangala Bangalore'), AIMessage('20 gyms were found.')],
                            [ready(ask_about=None)])
        events = list(coordinator.stream_events(thread, 'gyms in Koramangala Bangalore'))
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['scout_agent'])
        self.assertEqual([e['text'] for e in events if e['type'] == 'message'], ['20 gyms were found.'])
        self.assertEqual(self.answered, [])

    def test_the_question_is_not_lost_when_the_city_had_to_be_asked_first(self):
        asks = 'Which city is Koramangala in?'
        first = ready(status='needs_input', city=None, missing=['city'], question=asks, args=None)
        thread = self.start([call('scout_agent', request='gyms in Koramangala that have parking'), call('ask_user', question=asks),
                             call('scout_agent', request='gyms in Koramangala that have parking. Bangalore')], [first, ready()])
        events = list(coordinator.stream_events(thread, 'gyms in Koramangala that have parking'))
        self.assertEqual(events[-1], {'type': 'done', 'waiting': True})  # a report that needs input never goes to the answer agent
        events = list(coordinator.stream_events(thread, 'Bangalore'))
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['scout_agent', 'answer_agent'])
        self.assertEqual([e['text'] for e in events if e['type'] == 'message'], [self.ANSWER])
        self.assertEqual(len(self.model.efforts), 3)


if __name__ == '__main__':
    unittest.main()

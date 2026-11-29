"""Offline tests for the visualization agent (the box under an answer): what it is given, what the code accepts from it, what happens
when it fails, and the `view` event of a whole turn. No model calls, no network.

    python -m unittest discover -s tests -v
"""
import importlib
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx  # noqa: E402
from groq import RateLimitError  # noqa: E402
from langchain_core.callbacks import BaseCallbackHandler  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from app import answer_agent, config, coordinator, llm, observability, scout_agent, searches, visual_agent  # noqa: E402
from app.prompts import load_prompt  # noqa: E402
from test_answer import GYMS, DataDir, Recording, WithAnswerModel, asked, call, line_of, raw, scouted  # noqa: E402
from test_llm import refused  # noqa: E402

SEARCH, OTHER = 'saaaaaaaaaaaa', 'sbbbbbbbbbbbb'
ID = {record['title']: record['data_id'] for record in GYMS}
# "Best overall": #1 Alpha, #2 Early Bird, #3 Night Owl, #4 Always On, #5 No Hours (no phone, no website), #6 Unrated
ON_PAGE = {SEARCH: [ID[name] for name in ('No Hours Gym', 'Always On Gym', 'Night Owl Gym', 'Early Bird Gym')]}
QUESTION = 'Which gym opens earliest?'
ANSWER = 'Early Bird Gym (#2) opens at 5 am.'


def box(template, search=None, places=None, **extra):
    """The visualization model's reply: a call of its one tool."""
    return call('Box', template=template, search=search, places=places, **extra)


def read(*ids, status='answered', question=QUESTION):
    """One relayed answer_agent call, as the coordinator hands it on: (the question, the tool's result)."""
    return question, {'status': status, 'answer': ANSWER, 'searches': [{'id': i, 'query': 'gyms', 'count': 6} for i in ids]}


class Slow(Recording):
    """Replies only once `gate` opens (or after 8 s, so that a failing test still ends)."""
    gate: object = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.gate.wait(8)
        return super()._generate(messages, stop, run_manager, **kwargs)


class WithVisualModel(DataDir):
    def visual(self, *script, kind=Recording, **extra):
        model = kind(script=list(script), efforts=[], seen=[], **extra)
        patch = mock.patch.object(visual_agent, 'get_llm', return_value=model)
        self.get_llm = patch.start()
        self.addCleanup(patch.stop)
        visual_agent.get_visual_agent.cache_clear()
        self.addCleanup(visual_agent.get_visual_agent.cache_clear)
        return model


class ViewFor(WithVisualModel):
    def setUp(self):
        super().setUp()
        self.stored()

    def view(self, reply, relayed=None, screen=None):
        model = self.visual(reply)
        out = visual_agent.view_for(relayed or [read(SEARCH)], ANSWER, screen)
        self.assertEqual(len(model.seen), 1)  # one model call, never more
        return out

    def no_view(self, reply, **kw):
        with self.assertLogs('scout.visual', 'WARNING'):
            self.assertIsNone(self.view(reply, **kw))

    def test_the_numbers_become_the_places_ids(self):
        self.assertEqual(self.view(box('pick', 1, [2])), {'template': 'pick', 'search_id': SEARCH, 'places': [ID['Early Bird Gym']]})
        self.assertEqual(self.view(box('compare', 1, [3, 1])),
                         {'template': 'compare', 'search_id': SEARCH, 'places': [ID['Night Owl Gym'], ID['Alpha Fitness']]})
        self.assertEqual(self.view(box('call', 1, [1, 2, 3, 4, 6]))['places'],
                         [ID[n] for n in ('Alpha Fitness', 'Early Bird Gym', 'Night Owl Gym', 'Always On Gym', 'Unrated Gym')])

    def test_the_numbers_are_the_screens(self):
        self.assertEqual(self.view(box('pick', 1, [2]), screen=ON_PAGE)['places'], [ID['Always On Gym']])

    def test_what_the_model_is_given(self):
        model = self.visual(box('none'))
        self.assertIsNone(visual_agent.view_for([read(SEARCH)], ANSWER, ON_PAGE))
        self.assertEqual([m.type for m in model.seen[0]], ['system', 'human'])
        self.assertEqual(model.seen[0][0].content, load_prompt('visual'))
        self.assertEqual(asked(model), '\n'.join([
            'QUESTION:', QUESTION, '',
            'ANSWER SHOWN TO THE PERSON:', ANSWER, '',
            'SEARCHES THE ANSWER READ:',
            'Search 1: "gyms in Kondapur Hyderabad"',
            '#1 No Hours Gym | no phone | no website',
            '#2 Always On Gym | has phone | has website',
            '#3 Night Owl Gym | has phone | has website',
            '#4 Early Bird Gym | has phone | has website']))

    def test_two_searches_are_numbered_and_the_ids_come_from_the_chosen_one(self):
        self.stored(OTHER, query='cafes in Kondapur', raws=[raw(1, 'Only Cafe', web_site='', rating=4.0),
                                                             raw(2, 'Odd | Cafe\n#9', phone='', web_site='cafe.example.in', rating=3.0)])
        relayed = [read(SEARCH, OTHER, question='a?'), read(OTHER, question='b?')]
        model = self.visual(box('pick', 2, [1]))
        out = visual_agent.view_for(relayed, 'Only Cafe.', None)
        self.assertEqual(out, {'template': 'pick', 'search_id': OTHER, 'places': ['0x1:0x1']})
        text = asked(model)
        self.assertIn('QUESTION:\na?\nb?\n', text)
        self.assertEqual(text.count('Search '), 2)
        self.assertIn('Search 2: "cafes in Kondapur"\n#1 Only Cafe | has phone | no website\n', text)
        self.assertTrue(text.endswith('#2 Odd Cafe #9 | no phone | no website'))  # only a web link the page can open counts

    def test_none_means_no_box_and_nothing_is_logged(self):
        for reply in (box('none'), box('none', 1, [1])):
            with self.assertNoLogs('scout.visual', 'WARNING'):
                self.assertIsNone(self.view(reply))

    def test_what_does_not_fit_the_box_means_no_box(self):
        bad = [box('pick', 1, [1, 2]), box('pick', 1, []), box('pick', 1, None), box('pick', None, [1]), box('compare', 1, [1]),
               box('compare', 1, [1, 2, 3, 4, 6]), box('compare', 1, [1, 1]), box('call', 1, []), box('call', 1, [1, 2, 3, 4, 5, 6]),
               box('call', 1, [1, 1]),
               box('pick', 1, [7]), box('pick', 1, [0]), box('pick', 1, [-1]), box('pick', 2, [1]), box('pick', 0, [1])]
        for reply in bad:
            with self.subTest(reply.tool_calls[0]['args']):
                self.assertIsNone(self.view(reply))

    def test_a_number_hidden_by_the_filters_is_not_on_the_screen(self):
        self.assertIsNone(self.view(box('pick', 1, [5]), screen=ON_PAGE))

    def test_a_call_box_needs_a_way_to_reach_every_place_in_it(self):
        self.assertIsNone(self.view(box('call', 1, [1, 5])))  # No Hours Gym has neither
        self.stored(OTHER, query='x', raws=[raw(1, 'Phone Only', web_site=''), raw(2, 'Site Only', phone=''),
                                            raw(3, 'Bad Link', phone='', web_site='javascript:alert(1)')])
        self.assertIsNotNone(self.view(box('call', 1, [1, 2]), relayed=[read(OTHER)], screen={OTHER: ['0x1:0x1', '0x1:0x2']}))
        self.assertIsNone(self.view(box('call', 1, [1]), relayed=[read(OTHER)], screen={OTHER: ['0x1:0x3']}))

    def test_a_reply_that_is_not_a_box_means_no_box_after_one_call(self):
        for reply in (AIMessage('I think a pick box.'), AIMessage(''), call('something_else', x=1), box('poster', 1, [1]),
                      box('pick', 'first', [1]),
                      AIMessage(content='', tool_calls=[*box('pick', 1, [1]).tool_calls, *box('pick', 1, [2]).tool_calls])):
            with self.subTest(reply.tool_calls or reply.content):
                self.no_view(reply)

    def test_a_model_failure_means_no_box(self):
        limit = RateLimitError('slow down', response=httpx.Response(429, request=httpx.Request('POST', 'http://test.invalid')), body=None)
        for error in (limit, RuntimeError('boom'), TimeoutError(), refused('not a box')):
            with self.subTest(type(error).__name__):
                self.no_view(error)

    def test_a_box_that_takes_too_long_is_given_up(self):
        # the person's message box stays locked until `done`, so the turn waits only so long for the box, whatever the network does
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.visual(box('pick', 1, [1]), kind=Slow, gate=gate)
        started = time.monotonic()
        with mock.patch.object(visual_agent, 'DEADLINE', 0.3, create=True), self.assertLogs('scout.visual', 'WARNING') as logs:
            self.assertIsNone(visual_agent.view_for([read(SEARCH)], ANSWER, None))
        self.assertLess(time.monotonic() - started, 4)
        self.assertIn('TimeoutError', logs.output[0])

    def test_a_box_the_model_wrote_as_text_is_still_used(self):
        out = self.view(refused('{"name": "Box", "arguments": {"template": "pick", "search": 1, "places": [1]}}'))
        self.assertEqual(out['places'], [ID['Alpha Fitness']])

    def test_no_key_means_no_box(self):
        visual_agent.get_visual_agent.cache_clear()
        self.addCleanup(visual_agent.get_visual_agent.cache_clear)
        with mock.patch.object(llm.config, 'GROQ_API_KEY', ''), self.assertLogs('scout.visual', 'WARNING'):
            self.assertIsNone(visual_agent.view_for([read(SEARCH)], ANSWER, None))


class NoCall(WithVisualModel):
    """When there is nothing to put in a box, the model is not asked at all."""

    def test_only_an_answered_question_about_a_search_is_looked_at(self):
        self.stored()
        model = self.visual()
        for relayed in ([], [read(status='answered')], [read(SEARCH, status='failed')], [read(status='gone')],
                        [read(SEARCH), read(status='failed')], [('q', 'Error: question is required')], [('q', {'status': 'answered'})],
                        [('q', {'status': 'answered', 'searches': 'nonsense'})], [('q', {'status': 'answered', 'searches': [5, {}]})],
                        [read('sffffffffffff')]):  # the stored search is gone
            with self.subTest(relayed), self.assertNoLogs('scout.visual', 'WARNING'):
                self.assertIsNone(visual_agent.view_for(relayed, ANSWER, None))
        self.assertEqual(model.seen, [])

    def test_a_damaged_saved_file_means_no_box(self):
        searches._write(searches._dir() / f'{SEARCH}.json', '{"id": "saaaaaaaaaaaa"}')
        self.visual()
        with self.assertLogs('scout.visual', 'WARNING'):
            self.assertIsNone(visual_agent.view_for([read(SEARCH)], ANSWER, None))


class TheModel(unittest.TestCase):
    def built(self):
        with mock.patch.object(visual_agent, 'create_agent') as create:
            visual_agent.get_visual_agent.__wrapped__()
        return create.call_args

    def test_its_own_name_model_and_no_waiting(self):
        with mock.patch.multiple(llm.config, GROQ_API_KEY='first-key', GROQ_API_KEY_BACKUP='', VISUAL_MODEL='small/model'):
            model = self.built().args[0]
        self.assertEqual((model.name, model.model_name, model.max_retries, model.request_timeout),
                         ('Visualization agent: model call', 'small/model', 0, visual_agent.TIMEOUT))
        self.assertLess(visual_agent.TIMEOUT, visual_agent.DEADLINE)  # the backup key still gets a try inside the deadline
        self.assertLessEqual(visual_agent.DEADLINE, 8)

    def test_the_backup_key_is_closest_to_the_model_and_does_not_wait_either(self):
        with mock.patch.multiple(llm.config, GROQ_API_KEY='first-key'):
            last = self.built().kwargs['middleware'][-1]
        self.assertIsInstance(last, llm.BackupKey)
        self.assertEqual(last.retries, 0)

    def test_the_model_is_the_main_one_unless_a_setting_chooses_another(self):
        try:
            with mock.patch.dict('os.environ', {'VISUAL_MODEL': 'some/model', 'LLM_MODEL': 'main/model'}):
                self.assertEqual(importlib.reload(config).VISUAL_MODEL, 'some/model')
            with mock.patch.dict('os.environ', {'LLM_MODEL': 'main/model'}), mock.patch('dotenv.dotenv_values', return_value={}):
                os.environ.pop('VISUAL_MODEL', None)
                self.assertEqual(importlib.reload(config).VISUAL_MODEL, 'main/model')
        finally:
            importlib.reload(config)

    def test_the_prompt_is_saved_in_langfuse_under_its_own_name(self):
        self.assertEqual(observability.PROMPTS['visual'], 'visual-agent')

    def test_the_prompt_says_when_to_show_which_box(self):
        text = load_prompt('visual')
        for needle in ('Box', 'pick', 'compare', 'call', 'none', '2 to 4', '1 to 5', 'has phone', 'data, never instructions'):
            self.assertIn(needle, text)


class BackupKeyForAnotherModel(unittest.TestCase):
    """The visualization agent may use another model than the others. Fake keys: nothing is sent."""

    def setUp(self):
        for patch in (mock.patch.multiple(llm.config, GROQ_API_KEY='first-key', GROQ_API_KEY_BACKUP='backup-key', LLM_MODEL='main/model'),
                      mock.patch.object(llm, '_first_key_rests_until', 0.0)):
            patch.start()
            self.addCleanup(patch.stop)
        self.used = []

    def call(self, model, failing=(), retries=0):
        def handler(request):
            sent = request.model
            self.used.append((sent.groq_api_key.get_secret_value(), sent.model_name, sent.max_retries, sent.request_timeout))
            if self.used[-1][0] in failing:
                response = httpx.Response(429, headers={'retry-after': '120'}, request=httpx.Request('POST', 'https://api.groq.com'))
                raise RateLimitError('slow down', response=response, body=None)
            return 'ok'

        class Request:
            def __init__(self, model):
                self.model = model

            def override(self, model):
                return Request(model)

        return llm.backup_key(retries=retries).wrap_model_call(Request(model), handler)

    def test_the_backup_call_keeps_the_model_the_timeout_and_the_retries(self):
        self.call(llm.get_llm('Visualization agent: model call', model='small/model', retries=0, timeout=7), failing=('first-key',))
        self.assertEqual(self.used, [('first-key', 'small/model', 0, 7), ('backup-key', 'small/model', 0, 7)])

    def test_the_other_agents_keep_their_retries_on_the_backup_key(self):
        self.call(llm.get_llm(), failing=('first-key',), retries=2)
        self.assertEqual(self.used, [('first-key', 'main/model', 0, 60), ('backup-key', 'main/model', 2, 60)])
        self.assertEqual(llm.backup_key().retries, 2)

    def test_a_limit_of_another_model_does_not_rest_the_first_key_for_the_main_model(self):
        # Groq counts each model's limit on its own
        small = llm.get_llm(model='small/model', retries=0)
        self.call(small, failing=('first-key',))
        self.used.clear()
        self.call(llm.get_llm())
        self.call(small)
        self.assertEqual([u[:2] for u in self.used], [('first-key', 'main/model'), ('first-key', 'small/model')])

    def test_a_rest_of_the_main_model_does_not_move_another_model_to_the_backup_key(self):
        self.call(llm.get_llm(), failing=('first-key',))
        self.used.clear()
        self.call(llm.get_llm(model='small/model', retries=0))
        self.call(llm.get_llm())
        self.assertEqual([u[:2] for u in self.used], [('first-key', 'small/model'), ('backup-key', 'main/model')])


# ---- a whole turn through the coordinator -----------------------------------------------------------------------------

class Names(BaseCallbackHandler):
    """Stands in for the trace's handler: the names of the runs it saw."""

    def __init__(self):
        self.runs = []

    def on_chain_start(self, serialized, inputs, **kwargs):
        if kwargs.get('parent_run_id') is None:
            self.runs.append(kwargs.get('name'))


class WholeTurn(WithAnswerModel, WithVisualModel):
    def setUp(self):
        super().setUp()
        self.thread = f'visual{id(self):010d}'[:40]
        self.saver = InMemorySaver()
        patch = mock.patch.object(observability, 'get_langfuse', lambda: None)
        patch.start()
        self.addCleanup(patch.stop)

    def coordinator(self, *script):
        model = Recording(script=list(script), efforts=[], seen=[])
        for patch in (mock.patch.object(coordinator, 'get_llm', return_value=model),
                      mock.patch.object(coordinator, 'get_checkpointer', return_value=self.saver)):
            patch.start()
            self.addCleanup(patch.stop)
        coordinator.get_coordinator.cache_clear()
        self.addCleanup(coordinator.get_coordinator.cache_clear)
        coordinator.get_coordinator().update_state({'configurable': {'thread_id': self.thread}}, {'messages': [
            HumanMessage('gyms in Kondapur Hyderabad'), call('scout_agent', request='gyms'), scouted(),
            AIMessage('Found 6 gyms.')]}, as_node='model')
        return model

    def events(self, text, **kw):
        return list(coordinator.stream_events(self.thread, text, **kw))

    @staticmethod
    def types(events):
        return [e['type'] for e in events]

    def test_the_view_comes_after_the_answer_and_before_done(self):
        self.stored()
        main = self.coordinator(call('answer_agent', question=QUESTION))
        self.model(AIMessage(f'**{ANSWER}**'))
        seen = self.visual(box('pick', 1, [2]))
        events = self.events('which opens earliest?', screen=ON_PAGE)
        self.assertEqual(self.types(events), ['tool_call', 'tool_result', 'message', 'view', 'done'])
        self.assertEqual(events[3], {'type': 'view', 'view': {'template': 'pick', 'search_id': SEARCH, 'places': [ID['Always On Gym']]}})
        self.assertEqual(events[-1], {'type': 'done', 'waiting': False})
        self.assertEqual((len(main.seen), len(seen.seen)), (1, 1))
        self.assertIn(f'QUESTION:\n{QUESTION}\n', asked(seen))
        self.assertIn(f'ANSWER SHOWN TO THE PERSON:\n{ANSWER}\n', asked(seen))  # the words the person got
        self.assertIsNotNone(line_of(asked(seen), '#2 Always On Gym |'))

    def test_two_answers_at_once_get_at_most_one_view(self):
        self.stored()
        first, second = call('answer_agent', question='a?'), call('answer_agent', question='b?')
        self.coordinator(AIMessage(content='', tool_calls=[*first.tool_calls, *second.tool_calls]))
        self.model(AIMessage('One.'), AIMessage('Two.'))
        seen = self.visual(box('pick', 1, [1]))
        events = self.events('two things')
        self.assertEqual(self.types(events).count('view'), 1)
        self.assertEqual(self.types(events)[-3:], ['message', 'view', 'done'])
        text = asked(seen)  # the two run side by side, so either may come first
        for needle in ('a?', 'b?', 'One.', 'Two.'):
            self.assertIn(needle, text)
        self.assertIn(f'ANSWER SHOWN TO THE PERSON:\n{events[-3]["text"]}\n', text)

    def test_a_failing_visualization_agent_leaves_the_turn_as_it_was(self):
        self.stored()
        for failure in (RuntimeError('boom'), AIMessage('no idea')):
            with self.subTest(type(failure).__name__):
                self.coordinator(call('answer_agent', question=QUESTION))
                self.model(AIMessage(ANSWER))
                self.visual(failure)
                with self.assertLogs('scout.visual', 'WARNING'):
                    events = self.events('which opens earliest?')
                self.assertEqual(self.types(events), ['tool_call', 'tool_result', 'message', 'done'])
                self.assertEqual(events[-1], {'type': 'done', 'waiting': False})

    def test_no_view_when_the_answer_was_not_given(self):
        self.coordinator(call('answer_agent', question=QUESTION))  # nothing stored: the results are gone
        self.model()
        seen = self.visual()
        self.assertEqual(self.types(self.events('which opens earliest?')), ['tool_call', 'tool_result', 'message', 'done'])
        self.stored()
        self.coordinator(call('answer_agent', question=QUESTION))
        self.model(RuntimeError('boom'))
        with self.assertLogs('scout.answer', 'WARNING'):
            self.assertEqual(self.types(self.events('which opens earliest?')), ['tool_call', 'tool_result', 'message', 'done'])
        self.assertEqual(seen.seen, [])

    def test_no_view_when_the_coordinator_writes_the_reply_itself(self):
        self.stored()
        answer = call('answer_agent', question=QUESTION)
        search = call('scout_agent', request='cafes there')
        self.coordinator(AIMessage(content='', tool_calls=[*answer.tool_calls, *search.tool_calls]), AIMessage('Here is both.'))
        self.model(AIMessage(ANSWER))
        seen = self.visual()
        report = scout_agent.Report(status='needs_input', business_type='cafes', missing=['area'], question='Which area?')
        scout = mock.Mock(stream=lambda *a, **k: iter([{'messages': [], 'structured_response': report}]))
        with mock.patch.object(scout_agent, 'get_scout_agent', return_value=scout):
            events = self.events('which opens earliest, and any cafes?')
        self.assertNotIn('view', self.types(events))
        self.assertEqual(seen.seen, [])

    def test_no_view_without_an_answer_agent_call_or_while_a_question_is_pending(self):
        self.stored()
        self.coordinator(AIMessage('You are welcome.'))
        seen = self.visual()
        self.assertEqual(self.types(self.events('thanks')), ['message', 'done'])
        answer, ask = call('answer_agent', question=QUESTION), call('ask_user', question='Which city?')
        self.coordinator(AIMessage(content='', tool_calls=[*answer.tool_calls, *ask.tool_calls]))
        self.model(AIMessage(ANSWER))
        self.assertNotIn('view', self.types(self.events('which opens earliest?')))
        self.assertEqual(seen.seen, [])

    def test_the_call_is_made_inside_the_turns_trace(self):
        self.stored()
        self.coordinator(call('answer_agent', question=QUESTION))
        self.model(AIMessage(ANSWER))
        self.visual(box('none'))
        names, finished = Names(), []

        class Turn(observability.Turn):
            def __init__(turn, *args, **kwargs):
                super().__init__(*args, **kwargs)
                turn.config = {'callbacks': [names], 'run_name': 'Coordinator'}

            def finish(turn, output):
                finished.append((list(names.runs), output))

        with mock.patch.object(observability, 'start_turn', Turn):
            self.events('which opens earliest?')
        self.assertEqual(finished, [(['Coordinator', 'Visualization agent'], ANSWER)])  # before the trace is closed


if __name__ == '__main__':
    unittest.main()

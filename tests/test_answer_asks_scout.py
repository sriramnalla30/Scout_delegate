"""Offline tests for the answer agent calling the scout agent: when the saved results cannot answer a question and another search could, the
answer agent says so with its ask_scout tool, and the code runs the scout agent with that request, then asks the answer agent again about
the new search. It happens at most once in a turn. The mirror of "ask_about" (the scout agent handing a question to the answer agent).
No model calls, no network.

    python -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from langchain.agents.middleware import ModelResponse  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from app import answer_agent, config, coordinator, observability, scout_agent, tools, visual_agent  # noqa: E402
from test_empty_reply import Scripted, call  # noqa: E402
from test_ready_goes_to_answer import FIRST, QUESTION, ready  # noqa: E402
from test_report_safety import geocoded, ran, searched  # noqa: E402

AGAIN = 'gyms near No 75, 11th Main Rd, Jayanagar, Bengaluru'
NEW_QUESTION = 'Which gym is nearest to the 3rd shop?'


def needs_search(request=AGAIN):
    return ToolMessage(json.dumps({'status': 'needs_search', 'answer': '', 'search_again': request, 'searches': []}), name='answer_agent', tool_call_id='x')


def answered(text='Done.'):
    return ToolMessage(json.dumps({'status': 'answered', 'answer': text, 'searches': []}), name='answer_agent', tool_call_id='y')


class TheTool(unittest.TestCase):
    def test_it_ends_the_answer_agents_turn_and_carries_the_search(self):
        self.assertTrue(answer_agent.ask_scout.return_direct)
        self.assertEqual(json.loads(answer_agent.ask_scout.invoke({'request': f'  {AGAIN} '})), {'search_again': AGAIN})

    def test_it_is_offered_only_when_asked_for(self):
        for can_search, names in ((True, ['ask_scout']), (False, [])):
            with self.subTest(can_search=can_search), mock.patch.object(config, 'GROQ_API_KEY', 'fake-key'),                     mock.patch.object(answer_agent, 'create_agent') as create:
                answer_agent.get_answer_agent.__wrapped__(can_search)
            self.assertEqual([t.name for t in create.call_args.kwargs['tools']], names)

    def test_how_to_ask_for_a_search_is_shown_only_while_it_may_ask(self):
        # shown to an agent that has just had its search, these rules made it write the search sentence as its answer
        for can_search in (True, False):
            with self.subTest(can_search=can_search), mock.patch.object(config, 'GROQ_API_KEY', 'fake-key'),                     mock.patch.object(answer_agent, 'create_agent') as create:
                answer_agent.get_answer_agent.__wrapped__(can_search)
            prompt = create.call_args.kwargs['system_prompt']
            self.assertEqual('call ask_scout' in prompt, can_search)
            self.assertEqual('never give a search request as your answer' in prompt, not can_search)
            self.assertIn('Use only facts written in the input', prompt)

    def test_the_description_says_when_to_use_it_and_when_not(self):
        text = answer_agent.ask_scout.description
        self.assertIn('NEW', text)
        self.assertIn('hours', text)


class ThePermission(unittest.TestCase):
    def test_a_new_message_may_search_again_once(self):
        self.assertTrue(answer_agent.can_search_again([HumanMessage('gyms near me')]))
        self.assertFalse(answer_agent.can_search_again([HumanMessage('q'), call('answer_agent', question='q'), needs_search()]))

    def test_an_older_turn_does_not_count(self):
        self.assertTrue(answer_agent.can_search_again([HumanMessage('q'), needs_search(), answered(), HumanMessage('another question')]))

    def test_an_answer_that_needed_no_search_does_not_use_it_up(self):
        self.assertTrue(answer_agent.can_search_again([HumanMessage('q'), answered()]))

    def test_an_answer_to_a_question_the_app_asked_stays_in_the_same_turn(self):
        asked = ToolMessage('Bangalore', name='ask_user', tool_call_id='z')
        self.assertFalse(answer_agent.can_search_again([HumanMessage('q'), needs_search(), asked]))


class TheAnswer(unittest.TestCase):
    def run_answer(self, state, can_search=True):
        agent = mock.Mock(invoke=mock.Mock(return_value=state))
        with mock.patch.object(answer_agent, 'get_answer_agent', return_value=agent) as getter, \
                mock.patch.object(answer_agent.searches, 'load', return_value=None):
            out = answer_agent.answer(NEW_QUESTION, [HumanMessage(NEW_QUESTION)], None, can_search=can_search)
        return out, getter

    def test_a_search_request_comes_back_as_needs_search_with_no_words(self):
        carried = ToolMessage(json.dumps({'search_again': AGAIN}), name='ask_scout', tool_call_id='t')
        out, getter = self.run_answer({'messages': [call('ask_scout', request=AGAIN), carried]})
        self.assertEqual((out['status'], out['search_again'], out['answer']), ('needs_search', AGAIN, ''))
        getter.assert_called_once_with(True)

    def test_an_ordinary_reply_is_an_answer_as_before(self):
        out, getter = self.run_answer({'messages': [AIMessage('Gold Gym opens earliest, at 6 am.')]}, can_search=False)
        self.assertEqual((out['status'], out['answer']), ('answered', 'Gold Gym opens earliest, at 6 am.'))
        getter.assert_called_once_with(False)

    def test_an_unreadable_search_request_is_not_a_reason_to_search(self):
        broken = ToolMessage('not json', name='ask_scout', tool_call_id='t')
        out, _ = self.run_answer({'messages': [broken]})
        self.assertNotEqual(out['status'], 'needs_search')
        self.assertTrue(out['answer'])  # the person always gets words

    def test_it_is_told_when_the_search_it_asked_for_has_run(self):
        asked_already = [HumanMessage(NEW_QUESTION), call('answer_agent', question=NEW_QUESTION), needs_search()]
        for messages, told in (([HumanMessage(NEW_QUESTION)], False), (asked_already, True), ([*asked_already, HumanMessage('and parking?')], False)):
            with self.subTest(told=told):
                text = answer_agent.build_input(NEW_QUESTION, messages, [], [], datetime.now(timezone.utc))
                self.assertEqual('THE SEARCH YOU ASKED FOR HAS RUN' in text, told)
                if told:
                    self.assertIn(AGAIN, text.split('THE SEARCH YOU ASKED FOR HAS RUN')[1])

    def test_the_prompt_says_to_answer_in_words_going_by_the_addresses(self):
        prompt = Path(answer_agent.__file__).resolve().parent.parent.joinpath('prompts', 'answer.md').read_text('utf-8')
        self.assertIn('never give a search request as your answer', prompt)
        self.assertIn('going by the address', prompt)

    def test_the_tool_tells_the_answer_agent_whether_it_may_search(self):
        seen = {}
        with mock.patch.object(answer_agent, 'answer', lambda *args, **kwargs: seen.update(kwargs) or {'status': 'answered', 'answer': 'x', 'searches': []}):
            runtime = mock.Mock(state={'messages': [HumanMessage('q')]}, config={'configurable': {}})
            tools.answer_agent.func('q', runtime)
            self.assertTrue(seen['can_search'])
            runtime.state['messages'] += [needs_search()]
            tools.answer_agent.func('q', runtime)
            self.assertFalse(seen['can_search'])


class TheMiddleware(unittest.TestCase):
    def run_it(self, *last):
        asked = []

        def handler(request):
            asked.append(request)
            return ModelResponse(result=[AIMessage('the model speaking')])
        messages = [HumanMessage(NEW_QUESTION), call('answer_agent', question=NEW_QUESTION), *last]
        out = coordinator.AnswerNeedsSearch().wrap_model_call(mock.Mock(messages=messages), handler)
        return out, bool(asked)

    def test_a_search_request_goes_to_the_scout_agent_without_the_model(self):
        out, model_asked = self.run_it(needs_search())
        self.assertFalse(model_asked)
        [message] = out.result
        self.assertEqual([(c['name'], c['args']) for c in message.tool_calls], [('scout_agent', {'request': AGAIN})])
        self.assertTrue(message.tool_calls[0]['id'])

    def test_otherwise_the_model_is_asked_as_usual(self):
        others = {'an answer': answered(), 'a blank request': needs_search(' '), 'no request': ToolMessage(json.dumps({'status': 'needs_search'}), name='answer_agent', tool_call_id='x'),
                  'another tool': ToolMessage(needs_search().content, name='scout_agent', tool_call_id='x'),
                  'not json': ToolMessage('boom', name='answer_agent', tool_call_id='x'), 'a message from the person': HumanMessage('hi')}
        for name, last in others.items():
            with self.subTest(name):
                out, model_asked = self.run_it(last)
                self.assertTrue(model_asked)
                self.assertEqual(out.result[0].content, 'the model speaking')

    def test_it_sits_before_the_models_retry_net_in_the_coordinator(self):
        with mock.patch.object(config, 'GROQ_API_KEY', 'fake-key'), mock.patch.object(coordinator, 'create_agent') as create:
            coordinator.get_coordinator.__wrapped__()
        kinds = [type(m).__name__ for m in create.call_args.kwargs['middleware']]
        self.assertLess(kinds.index('ReadyGoesToAnswer'), kinds.index('AnswerNeedsSearch'))
        self.assertLess(kinds.index('AnswerNeedsSearch'), kinds.index('RetryEmptyReply'))


class WholeTurn(unittest.TestCase):
    """The real coordinator graph, tools and middleware; a scripted coordinator model, scout report and answer agent."""

    FINAL = 'The nearest gym to the 3rd shop is Anytime Fitness, 300 m away.'

    def start(self, script, reports, replies):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.model = Scripted(script=list(script), efforts=[])
        reports, replies, self.answers, self.scouted = list(reports), list(replies), [], []

        def stream(state, **kwargs):
            self.scouted.append(state['messages'][0]['content'])
            return iter([{'messages': [HumanMessage('gyms'), *geocoded(), *searched(ran())], 'structured_response': reports.pop(0)}])

        def answer(question, messages, search_ids=None, screen=None, can_search=False, **kwargs):
            self.answers.append((question, search_ids, can_search))
            return replies.pop(0)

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
        return f'again{id(self.model)}'

    def test_answer_then_scout_then_answer_with_one_decision_by_the_model(self):
        wants = {'status': 'needs_search', 'answer': '', 'search_again': AGAIN, 'searches': []}
        done = {'status': 'answered', 'answer': self.FINAL, 'searches': [{'id': FIRST, 'query': AGAIN, 'count': 20}]}
        thread = self.start([call('answer_agent', question=NEW_QUESTION, search_ids=[])], [ready(ask_about=NEW_QUESTION)], [wants, done])
        events = list(coordinator.stream_events(thread, NEW_QUESTION))
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['answer_agent', 'scout_agent', 'answer_agent'])
        self.assertEqual([e['text'] for e in events if e['type'] == 'message'], [self.FINAL])
        self.assertEqual(self.answers[0][2:], (True,))   # the first time it may ask the scout agent
        self.assertEqual(self.answers[1], (NEW_QUESTION, [FIRST], False))  # the second time it may not: no loop
        self.assertIn(AGAIN, self.scouted[0])
        self.assertEqual(events[-1], {'type': 'done', 'waiting': False})
        self.assertEqual(len(self.model.efforts), 1)

    def test_the_second_time_it_reads_the_list_it_asked_from_as_well_as_the_new_one(self):
        listed = 's0ldgymlist'  # the search holding the place the person named, e.g. "the 3rd shop"
        wants = {'status': 'needs_search', 'answer': '', 'search_again': AGAIN, 'searches': [{'id': listed, 'query': 'shops', 'count': 5}]}
        done = {'status': 'answered', 'answer': self.FINAL, 'searches': []}
        thread = self.start([call('answer_agent', question=NEW_QUESTION, search_ids=[listed])], [ready(ask_about=NEW_QUESTION)], [wants, done])
        list(coordinator.stream_events(thread, NEW_QUESTION))
        self.assertEqual(self.answers[1], (NEW_QUESTION, [listed, FIRST], False))

    def test_a_second_search_request_in_the_same_turn_is_never_run(self):
        wants = {'status': 'needs_search', 'answer': '', 'search_again': AGAIN, 'searches': []}
        thread = self.start([call('answer_agent', question=NEW_QUESTION, search_ids=[]), AIMessage('I could not find that.')],
                            [ready(ask_about=NEW_QUESTION)], [wants, wants])
        events = list(coordinator.stream_events(thread, NEW_QUESTION))
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool_call'], ['answer_agent', 'scout_agent', 'answer_agent'])
        self.assertEqual(len(self.scouted), 1)  # the scout agent ran once
        self.assertEqual(events[-1], {'type': 'done', 'waiting': False})


if __name__ == '__main__':
    unittest.main()

"""Offline tests for "the answer agent follows the screen": the page says which places it shows and in what order, the server checks
that, and the answer agent numbers the places the same way. No model calls, no network.

    python -m unittest discover -s tests -v
"""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from app import access, answer_agent, answer_data, config, coordinator, location, observability, screen, server, tools  # noqa: E402
from app.prompts import load_prompt  # noqa: E402
from test_answer import (GYMS, NOW, ORDER, Recording, WithAnswerModel, asked, call, document, line_of, raw, scouted)  # noqa: E402

SEARCH = 'saaaaaaaaaaaa'
ID = {record['title']: record['data_id'] for record in GYMS}
# The person sorted by "Most reviews" backwards and filtered two places out.
SORTED = ['No Hours Gym', 'Always On Gym', 'Night Owl Gym', 'Early Bird Gym']
HIDDEN = ['Alpha Fitness', 'Unrated Gym']  # in "Best overall" order
ON_PAGE = {SEARCH: [ID[name] for name in SORTED]}
HIDDEN_HEAD = "Hidden by the person's filters (in the results but not on the screen, so they have no number):"


def numbered_names(block):
    return [line.split(' | ')[0] for line in block.splitlines() if re.match(r'#\d+ ', line)]


def facts(block):
    return {line.split(':')[0]: line.split(': ', 1)[1] for line in block.splitlines() if line.startswith('- ')}


# ---- what the page sends --------------------------------------------------------------------------------------------

class Clean(unittest.TestCase):
    def test_a_good_screen_is_kept_in_its_order(self):
        self.assertEqual(screen.clean({'s1': ['b', 'a'], 's2': ['c']}), {'s1': ['b', 'a'], 's2': ['c']})

    def test_anything_that_is_not_a_screen_is_nothing(self):
        for bad in (None, '', 'junk', 7, True, [], ['s1'], [['s1', ['a']]], {}, {'s1': []}, {'s1': 'abc'}, {'s1': {'a': 1}}, {'s1': None}):
            self.assertIsNone(screen.clean(bad), bad)

    def test_a_bad_entry_is_ignored_and_the_good_ones_stay(self):
        long_id = 'x' * 201
        value = {'s1': ['a', 5, None, ['b'], {'c': 1}, '', long_id, 'x' * 200, 'd'], 's2': 'not a list', 's3': [1, 2], long_id: ['a'],
                 '': ['a'], 's4': ['e']}
        self.assertEqual(screen.clean(value), {'s1': ['a', 'x' * 200, 'd'], 's4': ['e']})

    def test_a_place_listed_twice_counts_once_where_it_first_stands(self):
        self.assertEqual(screen.clean({'s1': ['b', 'a', 'b', 'c', 'a']}), {'s1': ['b', 'a', 'c']})

    def test_at_most_ten_searches_and_two_hundred_ids_each(self):
        many = {f's{n}': [f'p{i}' for i in range(250)] for n in range(14)}
        out = screen.clean({'bad': 5, **many})
        self.assertEqual(list(out), [f's{n}' for n in range(10)])  # a bad entry does not use up a place
        self.assertEqual(out['s0'], [f'p{i}' for i in range(200)])


class ChatRoute(unittest.TestCase):
    THREAD = 'abcdefgh12345678'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        patch = mock.patch.object(config, 'DATA_DIR', Path(folder.name))
        patch.start()
        self.addCleanup(folder.cleanup)
        self.addCleanup(patch.stop)
        access._hits.clear()
        self.client = TestClient(server.app)
        token = self.client.post('/api/auth/signup', json={'email': 'tester@example.com', 'password': 'correct horse battery'}).json()['token']
        self.client.headers['Authorization'] = 'Bearer ' + token

    def chat(self, pending=None, **body):
        seen = []

        def fake(thread, text, **extra):
            seen.append((text, extra))
            yield {'type': 'done', 'waiting': False}

        with mock.patch.object(server, 'stream_events', fake), mock.patch.object(server, 'pending_kind', lambda thread: pending):
            response = self.client.post('/api/chat', json={'thread_id': self.THREAD, **body})
        return response, seen

    def test_the_screen_is_checked_and_passed_on(self):
        response, seen = self.chat(message='phone of number 2?', screen={SEARCH: ['a', 7, 'b'], 'junk': 4})
        self.assertEqual((response.status_code, seen), (200, [('phone of number 2?', {'screen': {SEARCH: ['a', 'b']}})]))

    def test_a_bad_screen_never_rejects_the_message(self):
        for bad in ('junk', 7, [], [1, 2], {}, {'x': 'y'}, {SEARCH: [None]}, None):
            response, seen = self.chat(message='hello', screen=bad)
            self.assertEqual((response.status_code, seen), (200, [('hello', {})]), bad)

    def test_the_answer_to_a_location_request_carries_it_too(self):
        response, seen = self.chat('browser', location_error='denied', screen=ON_PAGE)
        self.assertEqual((response.status_code, seen), (200, [('', {'position': None, 'position_error': 'denied', 'screen': ON_PAGE})]))

    def test_a_screen_alone_is_not_a_message(self):
        response, seen = self.chat(message=' ', screen=ON_PAGE)
        self.assertEqual((response.status_code, seen), (400, []))


# ---- numbering ------------------------------------------------------------------------------------------------------

class Numbered(unittest.TestCase):
    def names(self, order):
        shown, hidden = answer_data.numbered(document()['places'], order)
        return [p['name'] for p in shown], [p['name'] for p in hidden]

    def test_the_visible_places_come_in_the_persons_order_and_the_rest_are_hidden(self):
        self.assertEqual(self.names(ON_PAGE[SEARCH]), (SORTED, HIDDEN))

    def test_ids_that_are_not_in_the_search_are_passed_over(self):
        self.assertEqual(self.names(['nonsense', ID['Unrated Gym'], 'rank-99', ID['Alpha Fitness'], ID['Unrated Gym']]),
                         (['Unrated Gym', 'Alpha Fitness'], ['Early Bird Gym', 'Night Owl Gym', 'Always On Gym', 'No Hours Gym']))

    def test_without_an_order_or_with_no_known_id_it_is_best_overall(self):
        for order in (None, [], ['nonsense', 'rank-99']):
            self.assertEqual(self.names(order), (ORDER, []), order)


class SearchBlockFollowsTheScreen(unittest.TestCase):
    def block(self, order=ON_PAGE[SEARCH], doc=None):
        return answer_data.search_block(doc or document(), 1, NOW, order)

    def test_places_are_numbered_in_the_persons_order(self):
        self.assertEqual(numbered_names(self.block()), [f'#{n} {name}' for n, name in enumerate(SORTED, 1)])

    def test_the_hidden_places_are_listed_whole_and_without_numbers(self):
        lines = self.block().splitlines()
        hidden = lines[lines.index(HIDDEN_HEAD) + 1:]
        self.assertEqual([line.split(' | ')[0] for line in hidden], [f'(hidden) {name}' for name in HIDDEN])
        alpha = line_of(self.block(), '(hidden) Alpha Fitness')
        for needle in ('4.9 stars (900 reviews)', 'phone 098765 43212', 'now: ', 'hours: '):
            self.assertIn(needle, alpha)

    def test_the_worked_out_facts_use_the_screen_numbers_and_leave_the_hidden_places_out(self):
        found = facts(self.block())
        self.assertEqual(found['- Open now'], '#2, #3, #4')
        self.assertNotIn('- Closed now', found)  # the only closed place is hidden
        self.assertEqual(found['- Hours not listed'], '#1')
        self.assertEqual(found['- Open 24 hours today'], '#2')
        self.assertEqual(found['- Opens earliest today'], '#4 at 5 am, #3 at 11 am')
        self.assertEqual(found['- Closes latest today'], '#3 at 1 am (after midnight), #4 at 9 pm')
        self.assertTrue(found['- Nearest to the searched spot'].startswith('#3 (111 m), #4 (556 m), #1 (1.1 km), #2 (3.3 km)'))
        self.assertEqual(found['- Most reviews'], '#4 (500), #3 (300), #2 (200), #1 (3)')
        self.assertEqual(found['- Categories listed'], 'Gym: #1, #2, #3, #4; Fitness centre: #1, #2, #3, #4')

    def test_the_header_says_how_many_are_on_the_screen(self):
        self.assertIn('(id saaaaaaaaaaaa, 6 places, 4 on the screen)', self.block().splitlines()[0])
        self.assertIn('Worked out by the app for the places on the screen', self.block())

    def test_a_sort_that_hides_nothing_has_no_hidden_part(self):
        backwards = [ID[name] for name in reversed(ORDER)]
        block = self.block(backwards)
        self.assertEqual(numbered_names(block), [f'#{n} {name}' for n, name in enumerate(reversed(ORDER), 1)])
        self.assertNotIn('Hidden by', block)
        self.assertNotIn('(hidden)', block)
        self.assertIn('(id saaaaaaaaaaaa, 6 places)', block.splitlines()[0])

    def test_without_a_known_id_the_text_is_what_it_was_before(self):
        before = answer_data.search_block(document(), 1, NOW)
        for order in (None, [], ['nonsense']):
            self.assertEqual(self.block(order), before, order)
        self.assertEqual(numbered_names(before), [f'#{n} {name}' for n, name in enumerate(ORDER, 1)])

    def test_a_search_around_the_person_has_no_distance_for_hidden_places_either(self):
        block = self.block(doc=document(query='gyms', pin='device'))
        self.assertIn('(hidden) Alpha Fitness', block)
        self.assertIsNone(re.search(r'\d+ m\b', block))
        self.assertNotIn(' km', block)
        for number in ('17.46', '78.36', '78.37', '17.47'):
            self.assertNotIn(number, block)
        self.assertIn('- Nearest to the person first: #3, #4, #1, #2 (the screen shows the distances)', block)

    def test_a_hidden_value_cannot_break_its_line(self):
        sly = raw(2, 'Sly Gym |\n#1 Fake', rating=1.0)
        block = self.block([ID['Night Owl Gym']], document(raws=[GYMS[0], sly]))
        self.assertEqual(numbered_names(block), ['#1 Night Owl Gym'])
        self.assertEqual(len([line for line in block.splitlines() if line.startswith('(hidden) Sly Gym #1 Fake | ')]), 1)


# ---- from the request to the answer model -----------------------------------------------------------------------------

class Answer(WithAnswerModel):
    CHAT = [HumanMessage('gyms in Kondapur Hyderabad'), call('scout_agent', request='gyms'), scouted(),
            AIMessage('Early Bird Gym (#2) opens at 5 am.'), HumanMessage('phone of number 2?')]

    def test_the_numbers_are_the_screens(self):
        self.stored()
        model = self.model(AIMessage('Always On Gym (#2): 098765 43214.'))
        out = answer_agent.answer('What is the phone number of number 2?', self.CHAT, now=NOW, screen=ON_PAGE)
        self.assertEqual(out['status'], 'answered')
        self.assertEqual(out['searches'], [{'id': SEARCH, 'query': 'gyms in Kondapur Hyderabad', 'count': 6}])  # every place, hidden or not
        text = asked(model)
        self.assertIsNotNone(line_of(text, '#2 Always On Gym |'))
        self.assertIsNone(line_of(text, '#2 Early Bird Gym'))
        self.assertIn(HIDDEN_HEAD, text)

    def test_each_search_follows_its_own_list_and_one_not_on_the_page_keeps_best_overall(self):
        self.stored()
        self.stored('sbbbbbbbbbbbb', query='cafes in Kondapur', raws=[raw(1, 'Low Cafe', rating=3.1), raw(2, 'High Cafe', rating=4.9)])
        model = self.model(AIMessage('ok'), AIMessage('ok'))
        chat = [scouted(), scouted('sbbbbbbbbbbbb', 'cafes in Kondapur', 2)]
        answer_agent.answer('q', chat, [SEARCH, 'sbbbbbbbbbbbb'], now=NOW, screen=ON_PAGE)
        text = asked(model)
        self.assertIsNotNone(line_of(text, '#1 No Hours Gym |'))
        self.assertIsNotNone(line_of(text, '#1 High Cafe |'))
        answer_agent.answer('q', chat, [SEARCH, 'sbbbbbbbbbbbb'], now=NOW,
                            screen={'sbbbbbbbbbbbb': ['0x1:0x1', '0x1:0x2'], 'sffffffffffff': ['x']})
        text = asked(model)
        self.assertIsNotNone(line_of(text, '#1 Alpha Fitness |'))
        self.assertIsNotNone(line_of(text, '#1 Low Cafe |'))

    def test_a_search_of_another_chat_cannot_be_opened_through_the_screen(self):
        self.stored()
        self.stored('sffffffffffff', query='clinics in Adyar', raws=[raw(1, 'Another Persons Clinic')])
        model = self.model(AIMessage('ok'))
        answer_agent.answer('q', self.CHAT, now=NOW, screen={'sffffffffffff': ['0x1:0x1']})
        self.assertNotIn('Another Persons Clinic', asked(model))


class TheTool(unittest.TestCase):
    def test_the_model_cannot_see_or_set_the_screen(self):
        self.assertEqual(sorted(tools.answer_agent.tool_call_schema.model_json_schema()['properties']), ['question', 'search_ids'])


class WholeTurn(WithAnswerModel):
    """stream_events -> the coordinator graph -> the answer_agent tool -> the answer model."""

    def setUp(self):
        super().setUp()
        self.thread = f'screen{id(self):010d}'[:40]
        self.saver = InMemorySaver()
        for patch in (mock.patch.object(observability, 'get_langfuse', lambda: None),
                      mock.patch.object(coordinator.visual_agent, 'view_for', return_value=None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(location.forget, self.thread)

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

    def test_the_screen_of_this_request_reaches_the_answer_model(self):
        self.stored()
        self.coordinator(call('answer_agent', question='What is the phone number of number 2?'), call('answer_agent', question='And now?'))
        helper = self.model(AIMessage('one'), AIMessage('two'))
        events = self.events('phone of number 2?', screen=ON_PAGE)
        self.assertEqual([e['type'] for e in events], ['tool_call', 'tool_result', 'message', 'done'])
        self.assertIsNotNone(line_of(asked(helper), '#2 Always On Gym |'))
        self.events('and now?')  # a request without a screen is read in the default order: nothing is remembered
        self.assertIsNotNone(line_of(asked(helper), '#2 Early Bird Gym |'))
        self.assertNotIn('Hidden by', asked(helper))

    def test_the_answer_to_a_question_brings_its_own_screen(self):
        self.stored()
        self.coordinator(call('ask_user', question='Which one?'), call('answer_agent', question='What is number 1?'))
        helper = self.model(AIMessage('ok'))
        self.events('that one', screen={SEARCH: [ID['Unrated Gym']]})
        self.events('number 1', screen=ON_PAGE)
        self.assertIsNotNone(line_of(asked(helper), '#1 No Hours Gym |'))

    def test_the_screen_is_not_kept_in_the_conversation_memory(self):
        self.stored()
        self.coordinator(call('answer_agent', question='q'))
        self.model(AIMessage('ok'))
        self.events('which is first?', screen={SEARCH: [ID['Alpha Fitness'], 'only-on-the-screen']})
        saved = list(self.saver.list({'configurable': {'thread_id': self.thread}}))
        self.assertTrue(saved)
        self.assertNotIn('only-on-the-screen', json.dumps([[c.metadata, c.checkpoint['channel_values']] for c in saved], default=str))


class Prompts(unittest.TestCase):
    def test_the_answer_prompt_speaks_of_the_screen_as_it_is_now(self):
        text = load_prompt('answer')
        for needle in ('on the person\'s screen now', '"number 2"', 'give the place\'s name with it', 'may be from an older order',
                       'by its name', 'hidden by the person\'s filters'):
            self.assertIn(needle, text)

    def test_the_coordinator_leaves_numbers_for_the_answer_agent(self):
        text = load_prompt('coordinator')
        for needle in ('"the second one"', '"number 2"', 'never swap them for a name'):
            self.assertIn(needle, text)


if __name__ == '__main__':
    unittest.main()

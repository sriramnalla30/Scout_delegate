"""Offline tests: a search result is never lost, whatever happens to the scout model after the search ran.

    python -m unittest discover -s tests -v
"""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx  # noqa: E402
from groq import APIConnectionError, BadRequestError, RateLimitError  # noqa: E402
from langchain.agents.structured_output import ToolStrategy  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from langchain_core.utils.function_calling import convert_to_openai_tool  # noqa: E402

from app import llm, scout_agent, tools  # noqa: E402
from app.scout_agent import GmapsArgs, Report  # noqa: E402
from test_llm import refused, request  # noqa: E402  (the same fake Groq 400 and model request)

FIRST, SECOND = 's0123456789ab', 'sba9876543210'
LAT, LNG = 12.93524, 77.62453
ARGS = {'query': 'gyms in Koramangala Bangalore', 'lat': LAT, 'lng': LNG, 'radius_m': None, 'lang': 'en'}
NULLS = {'status': 'ready', 'business_type': 'gyms', 'area': 'Koramangala', 'city': 'Bangalore', 'missing': None,
         'use_device_location': None, 'args': {**ARGS, 'lang': None}}


def scout_tool(request_text, said=None):
    """The scout_agent tool called the way a tool node calls it: with the chat so far (the person's message is `said`, by default the request itself)."""
    chat = SimpleNamespace(state={'messages': [HumanMessage(content=request_text if said is None else said)]})
    return tools.scout_agent.func(request_text, chat)


def geocoded(area='Koramangala', city='Bangalore', call_id='g1', lat=LAT, lng=LNG, error=None):
    """The geocode call the model made and what came back."""
    found = {'error': error} if error else {'lat': lat, 'lng': lng, 'display_name': area, 'km_from_city_centre': 5}
    return [AIMessage(content='', tool_calls=[{'name': 'geocode', 'args': {'area': area, 'city': city}, 'id': call_id}]),
            ToolMessage(content=json.dumps(found), name='geocode', tool_call_id=call_id)]


def ran(search_id=FIRST, count=20, **args):
    return {'ok': True, 'search_id': search_id, 'count': count, 'cached': False, 'elapsed_ms': 5, 'args': {**ARGS, **args},
            'highlights': {'avg_rating': 4.6}, 'top': [{'name': 'X', 'rating': 4.9, 'reviews': 10}]}


def broken():
    return {'ok': False, 'kind': 'timeout', 'message': 'The search took too long.', 'args': ARGS}


def searched(artifact, call_id='p1'):
    """The search_places call the model made, with the artifact the app keeps."""
    content = {'search_id': artifact['search_id'], 'count': artifact['count']} if artifact['ok'] else {'error': artifact['message']}
    return [AIMessage(content='', tool_calls=[{'name': 'search_places', 'args': artifact['args'], 'id': call_id}]),
            ToolMessage(content=json.dumps(content), name='search_places', tool_call_id=call_id, artifact=artifact)]


def rate_limited():
    response = httpx.Response(429, request=httpx.Request('POST', 'https://api.groq.com/openai/v1/chat/completions'))
    return RateLimitError('Error code: 429', response=response, body=None)


def unreachable():
    return APIConnectionError(request=httpx.Request('POST', 'https://api.groq.com/openai/v1/chat/completions'))


class NullsAreDefaults(unittest.TestCase):
    """The model writes null where it means "nothing": that is the default, not a broken report."""

    def test_null_becomes_the_default(self):
        report = Report.model_validate(NULLS)
        self.assertEqual(report.missing, [])
        self.assertIs(report.use_device_location, False)
        self.assertEqual(report.args.lang, 'en')

    def test_the_schema_groq_receives_allows_null(self):
        schema = ToolStrategy(Report).schema_specs[0].json_schema
        fields = {**{name: schema['properties'][name] for name in ('missing', 'use_device_location')},
                  'lang': schema['$defs']['GmapsArgs']['properties']['lang']}
        for name, field in fields.items():
            with self.subTest(name):
                self.assertIn({'type': 'null'}, field.get('anyOf', []))

    def test_real_values_are_kept(self):
        report = Report(status='needs_input', missing=['city'], use_device_location=True, args=GmapsArgs(query='gyms', lang='hi'))
        self.assertEqual((report.missing, report.use_device_location, report.args.lang), (['city'], True, 'hi'))


class WrappedReports(unittest.TestCase):
    """Groq's failed_generation can hold the report wrapped as the tool call it should have been."""

    def call(self, error):
        def handler(_request):
            raise error
        return llm.recover_structured_reply().wrap_model_call(request(), handler)

    def test_arguments_as_an_object_are_the_report(self):
        out = self.call(refused(json.dumps({'name': 'Report', 'arguments': NULLS})))
        self.assertEqual((out.structured_response.status, out.structured_response.area, out.structured_response.missing), ('ready', 'Koramangala', []))
        self.assertEqual(out.result[0].tool_calls[0]['args']['city'], 'Bangalore')

    def test_arguments_as_a_json_string_are_the_report(self):
        out = self.call(refused(json.dumps({'name': 'Report', 'arguments': json.dumps(NULLS)})))
        self.assertEqual(out.structured_response.city, 'Bangalore')

    def test_a_wrapped_invalid_report_still_raises(self):
        for arguments in ({'status': 'maybe'}, 'not json', None, 7):
            with self.subTest(arguments=arguments), self.assertRaises(BadRequestError):
                self.call(refused(json.dumps({'name': 'Report', 'arguments': arguments})))

    def test_an_object_with_other_keys_is_not_unwrapped(self):
        with self.assertRaises(BadRequestError):
            self.call(refused(json.dumps({'name': 'Report', 'arguments': NULLS, 'extra': 1})))


class SavedSearches(unittest.TestCase):
    def test_only_searches_that_stored_places_oldest_first(self):
        messages = [HumanMessage(content='gyms'), *geocoded(), *searched(ran(FIRST, 20)), *searched(broken(), 'p2'),
                    *searched(ran(None, 0), 'p3'), ToolMessage(content='boom', name='search_places', tool_call_id='p4'),
                    *searched(ran(SECOND, 3, query='yoga in Koramangala Bangalore'), 'p5')]
        self.assertEqual(scout_agent.saved_searches(messages), [{'id': FIRST, 'query': 'gyms in Koramangala Bangalore', 'count': 20},
                                                    {'id': SECOND, 'query': 'yoga in Koramangala Bangalore', 'count': 3}])

    def test_no_search_means_nothing_to_rescue(self):
        for messages in ([], geocoded(), searched(broken()), searched(ran(None, 0))):
            self.assertEqual(scout_agent.saved_searches(messages), [])
            self.assertIsNone(scout_agent.rescue(messages))


class Rescue(unittest.TestCase):
    def test_the_report_is_built_from_the_newest_good_search(self):
        newest = ran(SECOND, 3, query='yoga in Indiranagar Bangalore')
        out = scout_agent.rescue([*geocoded(), *searched(ran()), *geocoded('Indiranagar', call_id='g2'), *searched(newest, 'p2'), *searched(broken(), 'p3')])
        self.assertEqual(set(out), set(Report(status='ready').model_dump()) | {'search'})
        self.assertEqual({k: v for k, v in out.items() if k not in ('args', 'search')},
                         {'status': 'ready', 'business_type': 'yoga', 'area': 'Indiranagar', 'city': 'Bangalore', 'missing': [],
                          'question': None, 'problem': None, 'use_device_location': False, 'ask_about': None})
        self.assertEqual(out['args'], newest['args'])
        self.assertEqual(out['search'], {'id': SECOND, 'count': 3, 'cached': False, 'elapsed_ms': 5,
                                         'highlights': newest['highlights'], 'top': newest['top']})

    def test_without_a_geocode_call_there_is_no_area_or_city(self):
        out = scout_agent.rescue(searched(ran()))
        self.assertEqual((out['area'], out['city']), (None, None))

    def test_a_search_around_the_person_keeps_the_position_hidden(self):
        out = scout_agent.rescue(searched(ran(query='gyms', pin='device')))
        self.assertEqual((out['args']['lat'], out['args']['lng'], out['args']['pin']), (None, None, 'device'))

    def place(self, *parts):
        out = scout_agent.rescue([message for part in parts for message in part])
        return out['area'], out['city']

    def test_another_place_looked_up_after_the_search_does_not_rename_it(self):
        later = geocoded('Banjara Hills', 'Hyderabad', 'g2', lat=17.41560, lng=78.43470)
        self.assertEqual(self.place(geocoded(), searched(ran()), later), ('Koramangala', 'Bangalore'))

    def test_a_later_lookup_that_failed_does_not_rename_it(self):
        later = geocoded('Nowhere', 'Pune', 'g2', error='no map location found')
        self.assertEqual(self.place(geocoded(), searched(ran()), later), ('Koramangala', 'Bangalore'))

    def test_a_pin_within_the_rounding_of_the_search_is_the_same_pin(self):
        self.assertEqual(self.place(geocoded(lat=LAT + 0.00005, lng=LNG - 0.00005), searched(ran())), ('Koramangala', 'Bangalore'))

    def test_a_search_at_a_pin_no_lookup_returned_has_no_area_or_city(self):
        for lat, lng in ((LAT + 0.001, LNG), (LAT, LNG + 0.001)):
            self.assertEqual(self.place(geocoded(lat=lat, lng=lng), searched(ran())), (None, None))


class NullToolArguments(unittest.TestCase):
    """Groq checks tool arguments against the schema too, so a null that means "the default" must be allowed."""

    def test_the_schemas_groq_receives_allow_null(self):
        for tool, name in ((tools.search_places, 'lang'), (tools.geocode, 'country')):
            with self.subTest(name):
                field = convert_to_openai_tool(tool)['function']['parameters']['properties'][name]
                self.assertIn({'type': 'null'}, field.get('anyOf', []))

    def test_a_null_language_searches_in_english(self):
        with mock.patch.object(tools.searches, 'perform', return_value=ran()) as perform:
            tools.search_places.invoke({'query': 'gyms', 'lat': LAT, 'lng': LNG, 'lang': None})
        self.assertEqual(perform.call_args.args, ('gyms', LAT, LNG, None, 'en'))

    def test_a_null_country_looks_in_india(self):
        pin = {'lat': LAT, 'lng': LNG, 'name': 'Koramangala', 'exact': True}
        with mock.patch.object(tools.maps_pin, 'lookup', return_value=(pin, pin)) as lookup:
            tools.geocode.invoke({'area': 'Koramangala', 'city': 'Bangalore', 'country': None})
        lookup.assert_called_once_with('Koramangala, Bangalore, India', 'Bangalore, India')


class FakeScout:
    """A scout agent that streams these messages, then raises or finishes."""

    def __init__(self, messages, error=None, report=None):
        self.messages, self.error, self.report = [HumanMessage(content='gyms'), *messages], error, report

    def stream(self, payload, stream_mode=None):
        for end in range(1, len(self.messages) + 1):
            yield {'messages': self.messages[:end]}
        if self.error:
            raise self.error
        if self.report:
            yield {'messages': self.messages, 'structured_response': self.report}


class ScoutToolKeepsTheResult(unittest.TestCase):
    def run_tool(self, scout):
        self.written = []
        with mock.patch.object(scout_agent, 'get_scout_agent', return_value=scout), \
                mock.patch('app.tools.get_stream_writer', return_value=self.written.append), \
                mock.patch.object(scout_agent.searches, 'perform') as perform:
            result = scout_tool('gyms in Koramangala Bangalore')
        perform.assert_not_called()  # nothing here needs a new search
        self.assertEqual(self.written[-1], {'agent': 'scout', 'kind': 'result', 'data': result})
        return result

    def test_the_model_refused_after_a_good_search_the_places_still_reach_the_chat(self):
        with self.assertLogs('scout.tools', 'WARNING') as logs:
            result = self.run_tool(FakeScout([*geocoded(), *searched(ran())], error=refused('nonsense')))
        self.assertEqual((result['status'], result['search']['id'], result['area'], result['city']), ('ready', FIRST, 'Koramangala', 'Bangalore'))
        self.assertNotIn('saved', result)  # the only search is the one already shown
        self.assertIn('BadRequestError', logs.output[0])

    def test_any_error_after_a_good_search_is_rescued(self):
        with self.assertLogs('scout.tools', 'WARNING'):
            result = self.run_tool(FakeScout([*geocoded(), *searched(ran())], error=ValueError('boom')))
        self.assertEqual((result['status'], result['search']['id']), ('ready', FIRST))

    def test_only_an_error_that_is_not_the_models_is_logged_with_its_traceback(self):
        for error, traced in ((refused('nonsense'), False), (rate_limited(), False), (unreachable(), False), (ValueError('boom'), True)):
            with self.subTest(type(error).__name__), self.assertLogs('scout.tools', 'WARNING') as logs:
                self.run_tool(FakeScout([*geocoded(), *searched(ran())], error=error))
            self.assertIn(type(error).__name__, logs.output[0])
            self.assertEqual(bool(logs.records[0].exc_info), traced)
            if traced:
                self.assertIs(logs.records[0].exc_info[1], error)

    def check_that_fails(self, messages):
        """The model's report arrives, and checking it in code raises."""
        report = Report(status='ready', business_type='gyms', area='Koramangala', city='Bangalore', args=GmapsArgs(**ARGS))
        with mock.patch.object(scout_agent, 'complete', side_effect=KeyError('bug')):
            return self.run_tool(FakeScout(messages, report=report))

    def test_a_failing_check_of_the_report_after_a_good_search_is_rescued(self):
        with self.assertLogs('scout.tools', 'WARNING') as logs:
            result = self.check_that_fails([*geocoded(), *searched(ran())])
        self.assertEqual((result['status'], result['search']['id'], result['area']), ('ready', FIRST, 'Koramangala'))
        self.assertTrue(logs.records[0].exc_info)

    def test_a_failing_check_with_no_search_to_fall_back_on_still_raises(self):
        with self.assertLogs('scout.tools', 'WARNING'), self.assertRaises(KeyError):
            self.check_that_fails(geocoded())

    def test_a_rescued_report_lists_the_earlier_searches_too(self):
        with self.assertLogs('scout.tools', 'WARNING'):
            result = self.run_tool(FakeScout([*geocoded(), *searched(ran()), *searched(ran(SECOND, 3), 'p2')], error=rate_limited()))
        self.assertEqual(result['search']['id'], SECOND)
        self.assertEqual([s['id'] for s in result['saved']], [FIRST, SECOND])

    def test_a_model_error_before_any_search_is_a_failed_report_in_plain_words(self):
        for error in (refused('nonsense'), unreachable()):
            with self.subTest(type(error).__name__), self.assertLogs('scout.tools', 'WARNING'):
                result = self.run_tool(FakeScout(geocoded(), error=error))
            self.assertEqual(result, {'status': 'failed', 'problem': 'the model could not finish the report; please send the message again'})

    def test_a_rate_limit_asks_the_person_to_wait(self):
        with self.assertLogs('scout.tools', 'WARNING'):
            result = self.run_tool(FakeScout([], error=rate_limited()))
        self.assertEqual(result, {'status': 'failed', 'problem': 'the model is rate-limited right now; wait a minute and try again'})

    def test_another_error_before_any_search_still_raises(self):
        with self.assertLogs('scout.tools', 'WARNING'), self.assertRaises(KeyError):
            self.run_tool(FakeScout(geocoded(), error=KeyError('bug')))

    def test_no_report_after_a_good_search_returns_the_rescued_report(self):
        result = self.run_tool(FakeScout([*geocoded(), *searched(ran())]))
        self.assertEqual((result['status'], result['search']['id'], result['search']['count']), ('ready', FIRST, 20))

    def test_no_report_and_no_search_is_still_a_failure(self):
        result = self.run_tool(FakeScout(geocoded()))
        self.assertEqual(result, {'status': 'failed', 'problem': 'scout_agent returned no structured result'})

    def test_a_report_that_asks_for_more_still_carries_the_saved_search(self):
        report = Report(status='needs_input', business_type='yoga studios', area='Koramangala', city='Bangalore',
                        missing=['area'], question='Which area for the yoga studios?')
        result = self.run_tool(FakeScout([*geocoded(), *searched(ran())], report=report))
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['saved'], [{'id': FIRST, 'query': 'gyms in Koramangala Bangalore', 'count': 20}])

    def test_a_ready_report_for_the_only_search_has_no_saved_list(self):
        report = Report(status='ready', business_type='gyms', area='Koramangala', city='Bangalore', args=GmapsArgs(**ARGS))
        result = self.run_tool(FakeScout([*geocoded(), *searched(ran())], report=report))
        self.assertEqual((result['status'], result['search']['id']), ('ready', FIRST))
        self.assertNotIn('saved', result)

    def test_a_ready_report_after_two_searches_lists_both(self):
        yoga = 'yoga in Koramangala Bangalore'
        report = Report(status='ready', business_type='gyms', area='Koramangala', city='Bangalore', args=GmapsArgs(**ARGS))
        result = self.run_tool(FakeScout([*geocoded(), *searched(ran()), *searched(ran(SECOND, 3, query=yoga), 'p2')], report=report))
        self.assertEqual(result['search']['id'], FIRST)
        self.assertEqual([s['id'] for s in result['saved']], [FIRST, SECOND])


class ScriptedModel(BaseChatModel):
    """A scout model that does exactly what the script says: answers with a message, or fails with an error."""
    script: list

    @property
    def _llm_type(self) -> str:
        return 'scripted'

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return ChatResult(generations=[ChatGeneration(message=step)])


class RealScoutGraph(unittest.TestCase):
    """The real scout agent, tools and middleware; only the model, the map and the scraper are fakes."""

    def run_tool(self, *failures):
        calls = [AIMessage(content='', tool_calls=[{'name': name, 'args': args, 'id': name}]) for name, args in
                 (('geocode', {'area': 'Koramangala', 'city': 'Bangalore'}), ('search_places', ARGS))]
        model = ScriptedModel(script=[*calls, *failures])
        with mock.patch.object(scout_agent, 'get_llm', return_value=model), mock.patch.object(scout_agent, 'load_prompt', return_value='scout'):
            agent = scout_agent.get_scout_agent.__wrapped__()
        pin = {'lat': LAT, 'lng': LNG, 'name': 'Koramangala', 'exact': True}
        with mock.patch.object(scout_agent, 'get_scout_agent', return_value=agent), \
                mock.patch.object(tools.maps_pin, 'lookup', return_value=(pin, pin)), \
                mock.patch.object(tools.searches, 'perform', return_value=ran()) as perform, \
                mock.patch('app.tools.get_stream_writer', return_value=lambda event: None), mock.patch('time.sleep'):
            result = scout_tool('gyms in Koramangala Bangalore')
        perform.assert_called_once()
        self.assertEqual(model.script, [])  # every scripted turn was used
        return result

    def test_four_refusals_after_the_search_still_deliver_the_places(self):
        with self.assertLogs('scout.tools', 'WARNING'):
            result = self.run_tool(*[refused('nonsense') for _ in range(4)])
        self.assertEqual((result['status'], result['search']['id'], result['area']), ('ready', FIRST, 'Koramangala'))

    def test_the_production_reply_wrapped_with_null_missing_is_read_the_first_time(self):
        result = self.run_tool(refused(json.dumps({'name': 'Report', 'arguments': NULLS})))
        self.assertEqual((result['status'], result['business_type'], result['missing'], result['search']['id']), ('ready', 'gyms', [], FIRST))


def run_page(name: str, script: str):
    """One function of static/app.js, run for real by node with this script after it. Returns what the script printed, as JSON."""
    source = (Path(__file__).resolve().parent.parent / 'static' / 'app.js').read_text('utf-8')
    function = re.search(rf'^function {name}\(.*?^}}', source, re.M | re.S).group(0)
    done = subprocess.run(['node', '-e', f'{function}; {script}'], capture_output=True, text=True, encoding='utf-8', check=True)
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class LastSearchName(unittest.TestCase):
    """handle in static/app.js: what a later reply's heading calls "your search"."""

    def after(self, data):
        event = {'type': 'tool_result', 'agent': 'coordinator', 'name': 'scout_agent', 'data': data}
        return run_page('handle', 'var askMissing = [], turnWork = "", lastType = "cafes"; var think = () => {}, addResult = () => {}, explainScout = () => [""]; '
                                  f'handle({json.dumps(event)}); process.stdout.write(JSON.stringify(lastType));')

    def test_a_ready_result_is_named_by_its_business_type_else_its_query(self):
        self.assertEqual(self.after({'status': 'ready', 'business_type': 'gyms', 'args': ARGS}), 'gyms')
        self.assertEqual(self.after({'status': 'ready', 'business_type': None, 'args': ARGS}), 'gyms in Koramangala Bangalore')

    def test_with_neither_and_for_other_results_the_old_name_stays(self):
        for data in ({'status': 'ready', 'business_type': None, 'args': None}, {'status': 'ready'},
                     {'status': 'failed', 'args': ARGS}, {'status': 'needs_input', 'business_type': 'gyms', 'args': ARGS}):
            self.assertEqual(self.after(data), 'cafes', data)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class PageTitle(unittest.TestCase):
    """foundHead in static/app.js, run for real."""

    def title(self, data):
        return run_page('foundHead', f'process.stdout.write(JSON.stringify(foundHead({json.dumps(data)})[1]));')

    def test_the_place_is_added_to_the_title_only_with_a_business_type(self):
        """Without a business type the title is the query, which already names the place."""
        data = {'args': ARGS, 'area': 'Koramangala', 'city': 'Bangalore', 'search': {'count': 20}}
        self.assertTrue(self.title({**data, 'business_type': None}).endswith('“gyms in Koramangala Bangalore”'))
        self.assertTrue(self.title({**data, 'business_type': 'gyms'}).endswith('“gyms” in Koramangala, Bangalore'))


if __name__ == '__main__':
    unittest.main()

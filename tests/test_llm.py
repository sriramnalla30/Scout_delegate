"""Offline tests for the model-call safety net: a report the model wrote as plain text is not lost.

    python -m unittest discover -s tests -v
"""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from groq import APIConnectionError, BadRequestError, InternalServerError, RateLimitError  # noqa: E402
from langchain.agents import create_agent  # noqa: E402
from langchain.agents.middleware import ModelResponse  # noqa: E402
from langchain.agents.structured_output import ToolStrategy  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402

from app import answer_agent, coordinator, llm, scout_agent  # noqa: E402
from app.scout_agent import Report  # noqa: E402

REPORT = {'status': 'ready', 'business_type': 'gyms', 'area': 'Koramangala', 'city': 'Bangalore',
          'args': {'query': 'gyms in Koramangala Bangalore', 'lat': 12.93524, 'lng': 77.62453, 'radius_m': None, 'lang': 'en'}}


def refused(text, code='tool_use_failed'):
    """The 400 Groq sends when the model wrote its answer as text where a tool call was required."""
    body = {'error': {'message': 'Tool choice is required, but model did not call a tool', 'type': 'invalid_request_error', 'code': code, 'failed_generation': text}}
    response = httpx.Response(400, request=httpx.Request('POST', 'https://api.groq.com/openai/v1/chat/completions'))
    return BadRequestError(f'Error code: 400 - {body}', response=response, body=body)


def request(schema=Report):
    return SimpleNamespace(response_format=ToolStrategy(schema) if schema else None)


class Recover(unittest.TestCase):
    def call(self, error, req=None):
        def handler(_request):
            raise error
        return llm.recover_structured_reply().wrap_model_call(req or request(), handler)

    def test_the_report_the_model_wrote_as_text_becomes_the_answer(self):
        out = self.call(refused(json.dumps(REPORT, indent=2)))
        self.assertIsInstance(out, ModelResponse)
        self.assertEqual((out.structured_response.status, out.structured_response.area), ('ready', 'Koramangala'))
        self.assertEqual(out.result[0].tool_calls[0]['name'], 'Report')
        self.assertEqual(out.result[1].tool_call_id, out.result[0].tool_calls[0]['id'])

    def test_a_report_in_a_code_fence_is_read_too(self):
        out = self.call(refused('```json\n' + json.dumps(REPORT) + '\n```'))
        self.assertEqual(out.structured_response.city, 'Bangalore')

    def test_a_fine_answer_passes_through(self):
        sentinel = object()
        self.assertIs(llm.recover_structured_reply().wrap_model_call(request(), lambda _r: sentinel), sentinel)

    def test_anything_else_is_raised_so_the_retry_can_ask_again(self):
        for error, req in ((refused('not json at all'), None), (refused(json.dumps({'status': 'maybe'})), None),   # not a valid report
                           (refused(json.dumps(REPORT), code='other_error'), None),                                 # another kind of 400
                           (refused(json.dumps(REPORT)), request(None))):                                           # the agent had no report to give
            with self.assertRaises(BadRequestError):
                self.call(error, req)

    def test_a_missing_failed_generation_is_raised(self):
        with self.assertRaises(BadRequestError):
            self.call(refused(None))


class Boom(BaseChatModel):
    """A model that always answers the way Groq refused: the report as text."""
    calls: int = 0

    @property
    def _llm_type(self):
        return 'boom'

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        raise refused(json.dumps(REPORT))


class InsideTheAgent(unittest.TestCase):
    def build(self, *middleware):
        model = Boom()
        return model, create_agent(model, tools=[], response_format=ToolStrategy(Report), middleware=list(middleware))

    def test_the_agent_finishes_with_the_recovered_report_on_the_first_call(self):
        model, agent = self.build(llm.retry_middleware(), llm.recover_structured_reply())
        done = agent.invoke({'messages': [{'role': 'user', 'content': 'gyms in Koramangala Bangalore'}]})
        self.assertEqual((done['structured_response'].status, done['structured_response'].args.lat), ('ready', 12.93524))
        self.assertEqual(model.calls, 1)  # no retries were needed

    def test_without_the_net_the_same_model_fails_after_its_retries(self):
        model, agent = self.build(llm.retry_middleware())
        with mock.patch('time.sleep'), self.assertRaises(BadRequestError):
            agent.invoke({'messages': [{'role': 'user', 'content': 'gyms in Koramangala Bangalore'}]})
        self.assertEqual(model.calls, 4)  # the first try and three retries, all refused


def answered(kind, status, headers=None):
    response = httpx.Response(status, headers=headers or {}, request=httpx.Request('POST', 'https://api.groq.com/openai/v1/chat/completions'))
    return kind(f'Error code: {status}', response=response, body=None)


def limited(wait='120'):
    return answered(RateLimitError, 429, {'retry-after': wait})


class FakeRequest:
    def __init__(self, model):
        self.model = model

    def override(self, model):
        return FakeRequest(model)


class BackupKey(unittest.TestCase):
    """When the first key's free limit is used up, the same call is made with the backup key. Fake keys: nothing is sent."""

    def setUp(self):
        self.now = 1000.0
        for patch in (mock.patch.multiple(llm.config, GROQ_API_KEY='first-key', GROQ_API_KEY_BACKUP='backup-key'),
                      mock.patch.object(llm, '_first_key_rests_until', 0.0), mock.patch.object(llm.time, 'monotonic', lambda: self.now)):
            patch.start()
            self.addCleanup(patch.stop)
        self.used, self.models = [], []

    def call(self, failing=None, model=None):
        def handler(request):
            key = request.model.groq_api_key.get_secret_value()
            self.used.append(key)
            self.models.append(request.model)
            if key in (failing or {}):
                raise failing[key]
            return key
        return llm.backup_key().wrap_model_call(FakeRequest(model or llm.get_llm('Scout agent: model call')), handler)

    def test_the_first_key_is_used_while_it_works(self):
        self.assertEqual((self.call(), self.used), ('first-key', ['first-key']))

    def test_a_used_up_limit_moves_the_same_call_to_the_backup_key(self):
        harder = llm.get_llm('Scout agent: model call').model_copy(update={'reasoning_effort': 'medium'})
        self.assertEqual(self.call({'first-key': limited()}, harder), 'backup-key')
        self.assertEqual(self.used, ['first-key', 'backup-key'])
        self.assertEqual((self.models[-1].reasoning_effort, self.models[-1].name, self.models[-1].model_name),
                         ('medium', 'Scout agent: model call', harder.model_name))

    def test_the_first_key_rests_as_long_as_groq_says_then_is_used_again(self):
        self.call({'first-key': limited('120')})
        self.used.clear()
        self.now += 119
        self.call()
        self.now += 2
        self.call()
        self.assertEqual(self.used, ['backup-key', 'first-key'])

    def test_while_resting_the_first_key_is_still_tried_if_the_backup_is_used_up(self):
        self.call({'first-key': limited()})
        self.used.clear()
        self.assertEqual(self.call({'backup-key': limited()}), 'first-key')
        self.assertEqual(self.used, ['backup-key', 'first-key'])

    def test_both_used_up_is_still_an_error(self):
        with self.assertRaises(RateLimitError):
            self.call({'first-key': limited(), 'backup-key': limited()})

    def test_a_server_that_cannot_be_reached_uses_the_backup_without_resting_the_first_key(self):
        for error in (answered(InternalServerError, 503), APIConnectionError(request=httpx.Request('POST', 'https://api.groq.com'))):
            self.used.clear()
            self.assertEqual(self.call({'first-key': error}), 'backup-key')
            self.call()
            self.assertEqual(self.used, ['first-key', 'backup-key', 'first-key'])

    def test_an_unreadable_reply_is_not_a_reason_to_change_keys(self):
        with self.assertRaises(BadRequestError):
            self.call({'first-key': refused('x')})
        self.assertEqual(self.used, ['first-key'])

    def test_without_a_backup_nothing_changes(self):
        with mock.patch.object(llm.config, 'GROQ_API_KEY_BACKUP', ''):
            self.assertEqual(llm.get_llm().max_retries, 2)
            with self.assertRaises(RateLimitError):
                self.call({'first-key': limited()})
        self.assertEqual(self.used, ['first-key'])
        self.assertEqual(llm.get_llm().max_retries, 0)  # with a backup there is no waiting on the first key: the backup answers

    def test_a_model_that_is_not_groq_is_left_alone(self):
        stand_in = SimpleNamespace(name='fake')
        with self.assertRaises(RateLimitError):
            llm.backup_key().wrap_model_call(FakeRequest(stand_in), mock.Mock(side_effect=limited()))

    def test_every_agent_has_it_closest_to_the_model(self):
        for module, build in ((coordinator, coordinator.get_coordinator), (scout_agent, scout_agent.get_scout_agent),
                              (answer_agent, answer_agent.get_answer_agent)):
            with mock.patch.object(module, 'create_agent') as create:
                build.__wrapped__()
            self.assertIsInstance(create.call_args.kwargs['middleware'][-1], llm.BackupKey, module.__name__)


if __name__ == '__main__':
    unittest.main()

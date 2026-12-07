import json
import logging
import time
import uuid

from groq import APIConnectionError, BadRequestError, InternalServerError, RateLimitError
from langchain.agents.middleware import AgentMiddleware, ModelResponse, ModelRetryMiddleware
from langchain_core.messages import AIMessage, ToolMessage
from langchain_groq import ChatGroq
from pydantic import BaseModel, ValidationError

from app import config

log = logging.getLogger('scout.llm')


def _chat(name: str | None, key: str, retries: int, model: str | None = None, timeout: float = 60) -> ChatGroq:
    return ChatGroq(model=model or config.LLM_MODEL, api_key=key, temperature=0,
                    reasoning_effort=config.LLM_REASONING_EFFORT, max_retries=retries, timeout=timeout, name=name)


def get_llm(name: str | None = None, model: str | None = None, retries: int | None = None, timeout: float = 60, key: str | None = None) -> ChatGroq:
    """`name` is what the model call is called in Langfuse, so each agent's calls can be told apart.
    With a backup key the first key is not waited on: a refused call goes straight to the backup (BackupKey).
    `model` is LLM_MODEL unless given; `retries` and `timeout` are for a call nobody should be kept waiting for.
    `key` is the agent's own Groq key; left out, it is GROQ_API_KEY."""
    key = key or config.GROQ_API_KEY
    if not key:
        raise RuntimeError('GROQ_API_KEY is not set. Add it to .env (see .env.example).')
    if retries is None:
        retries = 0 if config.GROQ_API_KEY_BACKUP else 2
    return _chat(name, key, retries, model, timeout)


REST_SECONDS, LONGEST_REST = 60.0, 3600.0
_rests_until: dict[str, float] = {}  # a refused key -> when it is tried again; agents on the same key share its limit, so they share its rest


def _rest_seconds(error: RateLimitError) -> float:
    """How long Groq says to wait (its retry-after header)."""
    try:
        return min(max(float(error.response.headers.get('retry-after')), 1.0), LONGEST_REST)
    except (TypeError, ValueError):
        return REST_SECONDS


class BackupKey(AgentMiddleware):
    """When Groq refuses a call because the first key's free limit is used up (429), the same call is made again with
    GROQ_API_KEY_BACKUP, so the person sees no error. The first key then rests for as long as Groq says, and calls go straight
    to the backup; if the backup is refused in that time, the first key is tried anyway. Each key rests on its own: the Coordinator's
    own key (GROQ_API_KEY_COORDINATOR) being used up does not move the Scout, whose key is a different one, to the backup. An unreachable server also moves the call
    to the backup, because the first key is no longer retried by the client. It must be the last middleware (closest to the model),
    so it changes the key of the request the other middleware settled on. Groq counts each model's limit on its own, so only
    LLM_MODEL, the model the main agents share, makes the first key rest or waits out that rest; another model asks the first key
    each time. `retries` is how often the client tries again on the backup key."""

    def __init__(self, retries: int = 2):
        super().__init__()
        self.retries = retries

    def wrap_model_call(self, request, handler):
        if not config.GROQ_API_KEY_BACKUP or not isinstance(request.model, ChatGroq):
            return handler(request)
        main = request.model.model_name == config.LLM_MODEL
        first = request.model.groq_api_key.get_secret_value()

        def on_backup():
            model = _chat(request.model.name, config.GROQ_API_KEY_BACKUP, self.retries, request.model.model_name,
                          request.model.request_timeout)
            return handler(request.override(model=model.model_copy(update={'reasoning_effort': request.model.reasoning_effort})))

        if main and time.monotonic() < _rests_until.get(first, 0.0):
            try:
                return on_backup()
            except (RateLimitError, InternalServerError, APIConnectionError):
                return handler(request)
        try:
            return handler(request)
        except RateLimitError as error:
            if main:
                rest = _rest_seconds(error)
                _rests_until[first] = time.monotonic() + rest
                log.warning('the first Groq key reached its limit on a call of %s: using the backup key for %.0f seconds', request.model.name, rest)
            else:
                log.warning('the first Groq key reached the limit of %s on a call of %s: using the backup key', request.model.model_name, request.model.name)
        except (InternalServerError, APIConnectionError) as error:
            log.warning('the model call failed (%s): trying the backup key', type(error).__name__)
        return on_backup()


def backup_key(retries: int = 2) -> BackupKey:
    return BackupKey(retries)


RETRYABLE_CODES = ('output_parse_failed', 'tool_use_failed')


def _is_unparseable_output(error: Exception) -> bool:
    """gpt-oss sometimes writes its reasoning where a tool call belongs; Groq answers 400.
    The same request usually succeeds on the next try, so only these codes are retried."""
    return isinstance(error, BadRequestError) and any(code in str(error) for code in RETRYABLE_CODES)


def retry_middleware() -> ModelRetryMiddleware:
    return ModelRetryMiddleware(max_retries=3, retry_on=_is_unparseable_output, on_failure='error',
                                initial_delay=0.4, backoff_factor=1.5, jitter=False)


def _failed_generation(error: BadRequestError) -> str | None:
    """What the model wrote, when Groq refused it as `tool_use_failed` ("Tool choice is required, but model did not call a tool")."""
    body = getattr(error, 'body', None)
    body = body.get('error', body) if isinstance(body, dict) else None
    text = body.get('failed_generation') if isinstance(body, dict) and body.get('code') == 'tool_use_failed' else None
    return text.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip() if isinstance(text, str) else None


def _unwrapped(text: str) -> str:
    """The report itself, when the model wrote it wrapped as the tool call it should have made: {"name": ..., "arguments": ...}."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not (isinstance(data, dict) and 'arguments' in data and data.keys() <= {'name', 'arguments'}):
        return text
    inner = data['arguments']
    return inner if isinstance(inner, str) else json.dumps(inner)


class RecoverStructuredReply(AgentMiddleware):
    """The agent is forced to answer with its structured report (a tool call). gpt-oss sometimes writes that report as plain text
    instead; Groq then answers 400 `tool_use_failed` and returns the text in `failed_generation`. Retrying the same request can fail
    the same way every time (it did on a hosted deployment), so when the text is a valid report it is used as the answer."""

    def wrap_model_call(self, request, handler):
        try:
            return handler(request)
        except BadRequestError as error:
            recovered = self._recover(error, request)
            if recovered is None:
                raise
            return recovered

    @staticmethod
    def _recover(error: BadRequestError, request) -> ModelResponse | None:
        text = _failed_generation(error)
        specs = getattr(request.response_format, 'schema_specs', None) or []
        if not text or len(specs) != 1 or not (isinstance(specs[0].schema, type) and issubclass(specs[0].schema, BaseModel)):
            return None
        try:
            reply = specs[0].schema.model_validate_json(_unwrapped(text))
        except (ValidationError, ValueError, json.JSONDecodeError):
            return None  # not a report: let the retry middleware ask again
        call_id = f'call_recovered_{uuid.uuid4().hex[:12]}'
        call = {'name': specs[0].name, 'args': reply.model_dump(mode='json'), 'id': call_id, 'type': 'tool_call'}
        note = request.response_format.tool_message_content or f'Returning structured response: {reply}'
        return ModelResponse(result=[AIMessage(content='', tool_calls=[call]), ToolMessage(content=note, tool_call_id=call_id, name=specs[0].name)],
                             structured_response=reply)


def recover_structured_reply() -> RecoverStructuredReply:
    return RecoverStructuredReply()


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    return ''.join(b.get('text', '') for b in content if isinstance(b, dict)) if isinstance(content, list) else ''


def _last_ai(response) -> AIMessage | None:
    messages = response.result if isinstance(response, ModelResponse) else [response]
    return next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)


def is_empty_reply(response) -> bool:
    """A model turn with no tool call and no text: nothing to run and nothing to show."""
    message = _last_ai(response)
    return message is not None and not message.tool_calls and not _text_of(message.content).strip()


REASONING_LADDER = {'low': 'medium', 'medium': 'high'}


def _stronger(model):
    """The same model asked to think a little harder, or the model itself when that is not possible."""
    effort = REASONING_LADDER.get(getattr(model, 'reasoning_effort', None))
    return model.model_copy(update={'reasoning_effort': effort}) if effort else model


class RetryEmptyReply(AgentMiddleware):
    """gpt-oss sometimes ends a turn with nothing at all (no tool call, no text, finish reason "stop"). It usually happens right after it wrote
    the one-sentence note before a tool call into its hidden reasoning: the call it meant to make never comes out. The person then sees a blank
    screen. An empty turn is never a decision, so the same request is asked again. The retries think a step harder: on the failing decision of
    a real chat that gave a tool call every time (8 of 8), where the first try gave one in only 4 of 8. The system prompt is not touched."""

    def __init__(self, retries: int = 3):
        super().__init__()
        self.retries = retries

    def wrap_model_call(self, request, handler):
        response = handler(request)
        for attempt in range(1, self.retries + 1):
            if not is_empty_reply(response):
                break
            log.warning('the model ended its turn with nothing (no tool call, no text): asking again (try %d of %d)', attempt, self.retries)
            request = request.override(model=_stronger(request.model))
            response = handler(request)
        return response


def retry_empty_reply(retries: int = 3) -> RetryEmptyReply:
    return RetryEmptyReply(retries)

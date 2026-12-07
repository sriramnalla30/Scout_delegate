"""The main agent. It keeps control of the whole flow:

    user message -> coordinator (generic prompt) -> scout_agent(request)
                      scout says needs_input(question)            -> ask_user(question) -> scout_agent(request + answer)
                      scout says needs_input, missing "location"  -> ask_browser() -> scout_agent(request + one sentence)
                      scout says ready(args, search)              -> coordinator tells the person what was found; the UI shows the stored results
                      ready, with a question the search cannot settle (ask_about)
                                                                  -> the code calls answer_agent with it, and its answer is the reply
    question about found places or the chat -> coordinator -> answer_agent(question, search ids) -> its answer goes to the person as written
                      then, outside the coordinator, the visualization agent may pick one ready-made box to show under that answer

The scout agent owns the knowledge of what the search needs: it calls geocode, then search_places (the Google Maps
scraper), or, for "near me" once the browser has given the position, the code searches around that position. The full results
never pass through the coordinator; they are stored by id (app/searches.py), and the UI and the answer agent
(app/answer_agent.py) load them. The coordinator only routes and relays: its model decides which agent a message is for.
Later agents (reviews, negotiation) plug in the same way: add a tool, or hand off with a LangGraph Command.
"""
import json
import logging
import sqlite3
import uuid
from functools import lru_cache

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelResponse
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from app import config, location, observability, visual_agent
from app.answer_agent import RELAY_STEP, can_search_again, relay_answer, search_request
from app.llm import backup_key, get_llm, retry_empty_reply, retry_middleware
from app.prompts import load_prompt
from app.tools import answer_agent, ask_browser, ask_user, scout_agent

log = logging.getLogger('scout.coordinator')


@lru_cache
def get_checkpointer() -> SqliteSaver:
    """The agent's memory, kept in a SQLite file so open conversations survive a restart."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(config.DATA_DIR / 'agent_memory.sqlite', check_same_thread=False))


QUESTION_TOOLS = ('ask_user', 'ask_browser')  # both put a question to the person, and only a scout report may call for one


class AnswerGoesToScout(AgentMiddleware):
    """Right after an answer, to ask_user or the sentence ask_browser returns, only the scout agent may decide what comes next. The
    prompt says so, but the model kept going straight to ask_browser on "use my location", or asked its own question again (also
    after the location was blocked), so the scout never saw the answer.
    When the model puts a question at that step, the code calls scout_agent with the last request plus the answer instead. A call
    to an agent, or a reply in words (the person dropped the search), stays as it is. Taking the two tools away from the model
    does not work: it calls them anyway and Groq refuses the whole reply. Nothing here reads what the person meant."""

    def wrap_model_call(self, request, handler):
        response = handler(request)
        messages = request.messages
        if not messages or messages[-1].type != 'tool' or messages[-1].name not in QUESTION_TOOLS:
            return response
        asked = [c['args'].get('request') for m in messages if m.type == 'ai' for c in m.tool_calls if c['name'] == 'scout_agent']
        reply = next((m for m in response.result if m.type == 'ai'), None)
        if not asked or reply is None or not any(c['name'] in QUESTION_TOOLS for c in reply.tool_calls):
            return response
        log.warning('the model put a question straight after an answer: handing the answer to scout_agent')
        handed = f'{str(asked[-1]).rstrip(". ")}. Answer: {_text(messages[-1].content)}'
        call = {'name': 'scout_agent', 'args': {'request': handed}, 'id': f'call_handed_{uuid.uuid4().hex[:12]}', 'type': 'tool_call'}
        return ModelResponse(result=[AIMessage(content='', tool_calls=[call])])


class ReadyGoesToAnswer(AgentMiddleware):
    """When the scout agent's report is ready and names a question the search cannot settle (ask_about), the code hands that
    question to the answer agent, about the search just run. The coordinator's model is not asked at that step, so it cannot
    reply with the count instead, or state something the report does not hold. Whether there is such a question is the scout
    agent's decision: nothing here reads what the person meant.
    When the search was one the answer agent itself asked for, it also gets the list it asked from: that list holds the place the
    person named ("the first gym"), without which the new places cannot be compared with it."""

    def wrap_model_call(self, request, handler):
        left = _left_to_answer(request.messages)
        if left is None:
            return handler(request)
        question, search_id = left
        asked = search_request(request.messages) or {}
        listed = [s['id'] for s in asked.get('searches') or [] if isinstance(s, dict) and s.get('id')]
        search_ids = list(dict.fromkeys([*listed[-1:], search_id]))  # the answer agent reads at most two
        call = {'name': 'answer_agent', 'args': {'question': question, 'search_ids': search_ids},
                'id': f'call_ready_{uuid.uuid4().hex[:12]}', 'type': 'tool_call'}
        return ModelResponse(result=[AIMessage(content='', tool_calls=[call])])


class AnswerNeedsSearch(AgentMiddleware):
    """The mirror of ReadyGoesToAnswer. When the answer agent says its saved results cannot answer and another search could (status
    needs_search), the code hands the search it asked for to the scout agent, as a normal scout_agent call: the new search is saved in
    this chat and shown like any other. The report that comes back goes to the answer agent as usual (ReadyGoesToAnswer, when the scout
    agent writes a question in ask_about). The coordinator's model is not asked at this step. The answer agent may ask only once in a
    turn (answer_agent.can_search_again), so the two agents cannot loop."""

    def wrap_model_call(self, request, handler):
        wanted = _search_wanted(request.messages)
        if wanted is None:
            return handler(request)
        call = {'name': 'scout_agent', 'args': {'request': wanted}, 'id': f'call_again_{uuid.uuid4().hex[:12]}', 'type': 'tool_call'}
        return ModelResponse(result=[AIMessage(content='', tool_calls=[call])])


def _search_wanted(messages) -> str | None:
    """The search the answer agent asked the scout agent for, when the last message is that request; else None."""
    if not messages or messages[-1].type != 'tool' or messages[-1].name != 'answer_agent':
        return None
    result = _json_or_text(messages[-1].content)
    wanted = result.get('search_again') if isinstance(result, dict) and result.get('status') == 'needs_search' else None
    if not (isinstance(wanted, str) and wanted.strip()) or not can_search_again(messages[:-1]):  # a second request in one turn is never run
        return None
    return wanted.strip()


def _left_to_answer(messages) -> tuple[str, str] | None:
    """(question, search id) when the last message is a ready scout report with a question left to answer, else None."""
    if not messages or messages[-1].type != 'tool' or messages[-1].name != 'scout_agent':
        return None
    report = _json_or_text(messages[-1].content)
    if not isinstance(report, dict) or report.get('status') != 'ready':
        return None
    question, search = report.get('ask_about'), report.get('search')
    search_id = search.get('id') if isinstance(search, dict) else None
    if not (isinstance(question, str) and question.strip() and search_id):
        return None
    return question.strip(), search_id


@lru_cache
def get_coordinator():
    return create_agent(get_llm('Coordinator: model call', key=config.GROQ_API_KEY_COORDINATOR or None), tools=[ask_user, ask_browser, scout_agent, answer_agent],
                        system_prompt=load_prompt('coordinator'), checkpointer=get_checkpointer(),
                        middleware=[retry_middleware(), AnswerGoesToScout(), ReadyGoesToAnswer(), AnswerNeedsSearch(), retry_empty_reply(), relay_answer(),
                                    backup_key()],
                        name='Coordinator')


# Shown when a turn ends with nothing for the person (the model gave an empty reply even after asking again): never a blank screen.
SILENT_NOTICE = 'I could not finish that. Please send your message again.'


def forget_thread(thread_id: str) -> None:
    get_checkpointer().delete_thread(thread_id)
    location.forget(thread_id)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return ''.join(b.get('text', '') for b in content if isinstance(b, dict))


def found_searches(result) -> list[str]:
    """The ids of the searches a scout report brought back: the one it shows, then every other one it saved, each once."""
    if not isinstance(result, dict):
        return []
    ids = [(result.get('search') or {}).get('id')] + [s.get('id') for s in result.get('saved') or [] if isinstance(s, dict)]
    return [i for i in dict.fromkeys(ids) if i]


def _json_or_text(content):
    text = _text(content)
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


def pending_kind(thread_id: str) -> str | None:
    """What this conversation is paused on: 'question' (ask_user, answered in words), 'browser' (ask_browser, answered by the
    device position) or None when it is not paused."""
    snapshot = get_coordinator().get_state({'configurable': {'thread_id': thread_id}})
    if not snapshot.interrupts:
        return None
    return 'browser' if (snapshot.interrupts[0].value or {}).get('kind') == 'browser' else 'question'


def is_waiting(thread_id: str) -> bool:
    """True when this conversation is paused on a question or on the browser position."""
    return pending_kind(thread_id) is not None


def thread_state(thread_id: str) -> dict:
    """Whether the agent's memory still holds this conversation, whether it awaits an answer, and which kind."""
    snapshot = get_coordinator().get_state({'configurable': {'thread_id': thread_id}})
    kind = 'browser' if snapshot.interrupts and (snapshot.interrupts[0].value or {}).get('kind') == 'browser' else 'question' if snapshot.interrupts else None
    return {'exists': bool(snapshot.values), 'waiting': bool(snapshot.interrupts), 'kind': kind}


def _turn_name(thread_id: str, text: str, waiting: bool) -> str:
    """"Turn 2 (answer): Indiranagar". Every message and every answer to a question starts a new turn."""
    messages = get_coordinator().get_state({'configurable': {'thread_id': thread_id}}).values.get('messages', [])
    asked = sum(1 for m in messages if m.type == 'ai' for c in m.tool_calls if c['name'] in ('ask_user', 'ask_browser'))
    started = sum(1 for m in messages if m.type == 'human') + asked - (1 if waiting else 0)
    short = text if len(text) <= 60 else text[:57] + '...'
    if waiting:
        return f'Turn {started + 1} (HITL answer): {short}'
    return f'Turn {started + 1} (message): {short}'


def browser_answer(thread_id: str, text: str, position: dict | None, error: str | None) -> str:
    """The answer to an ask_browser pause, as the one sentence the coordinator gets. The position itself goes into the holder
    (app/location.py) and nowhere else, so the conversation memory and the traces never contain it."""
    if position is not None:
        location.hold(thread_id, position)
        return 'Position received.'
    location.mark_unavailable(thread_id)
    if text:
        return f'The person typed instead: {text}.'
    return f'Position not available: {location.reason(error)}.'


def stream_events(thread_id: str, text: str, position: dict | None = None, position_error: str | None = None,
                  screen: dict | None = None):
    """Send one message (or the answer to a pending question) and yield plain-dict events:

    tool_call / tool_result   what the coordinator called, and what came back
    sub                       what the scout sub-agent did inside scout_agent
    interrupt                 the question for the person; the run is now paused
    browser                   the browser is asked for the person's position; the run is now paused
    message                   the coordinator's reply
    view                      after a reply that is the answer agent's: the box to show under it (app/visual_agent.py)
    done                      end of this turn, with waiting=True if a question or the position is pending

    `position` (a checked position) or `position_error` (a reason code) answers a pending browser request. They are
    ignored when nothing is waiting for a position, and `text` then answers like any message (typed instead).
    `screen` is what the person's page shows now (app/screen.py). It holds for this request only: the answer agent
    and the visualization agent number the places by it."""
    graph = get_coordinator()
    state_config = {'configurable': {'thread_id': thread_id}}
    kind = pending_kind(thread_id)
    waiting_now = kind is not None
    if kind == 'browser':
        text = browser_answer(thread_id, text if not (position or position_error) else '', position, position_error)
        payload = Command(resume=text)
    elif waiting_now:
        payload = Command(resume=text)
    else:
        payload = {'messages': [{'role': 'user', 'content': text}]}
    asked = ''
    if waiting_now:  # the question this answer replies to, so the trace shows the exchange and not a bare answer
        asked = 'Asked the browser for the position' if kind == 'browser' else ((get_coordinator().get_state(state_config).interrupts[0].value or {}).get('question', ''))
    # an answer shows as a chat: the question that was asked, then the person's labelled HITL answer
    chat_input = ([{'role': 'assistant', 'content': f'HITL question: {asked}'}, {'role': 'user', 'content': f'HITL answer: {text}'}]
                  if waiting_now else [{'role': 'user', 'content': text}])
    trace = observability.start_turn(thread_id, _turn_name(thread_id, text, waiting_now), chat_input, waiting_now)  # a Langfuse trace when configured
    if waiting_now:
        trace.hitl_answered(asked, text)
    run_config = {'configurable': {**state_config['configurable'], 'screen': screen}, **trace.config}
    waiting, shown = False, None  # shown: what the person ends up seeing, kept as the trace's output
    questions, results = {}, []  # of the tool calls now running: each question by call id, then (question, result) of each
    relayed = []  # the results the reply was relayed from, when it is the answer agent's own words
    try:
        for mode, chunk in graph.stream(payload, run_config, stream_mode=['updates', 'custom']):
            if mode == 'custom':
                if chunk.get('agent') == 'scout' and chunk.get('kind') == 'result':
                    for search_id in found_searches(chunk.get('data')):
                        trace.search_data(search_id)  # every place found, for the evals (the tool's own trace keeps only three)
                yield {'type': 'sub', **chunk}
                continue
            if '__interrupt__' in chunk:
                waiting = True
                for item in chunk['__interrupt__']:
                    if (item.value or {}).get('kind') == 'browser':
                        shown = 'Asks the browser for the position'
                        trace.hitl_asked(shown)
                        yield {'type': 'browser'}
                        continue
                    question = (item.value or {}).get('question', '')
                    shown = f'Asks the person: {question}'
                    trace.hitl_asked(question)
                    yield {'type': 'interrupt', 'question': question}
                continue
            for step, update in chunk.items():
                for message in (update or {}).get('messages', []):
                    if message.type == 'ai' and message.tool_calls:
                        questions = {call['id']: str(call['args'].get('question') or '') for call in message.tool_calls}
                        results = []
                        if _text(message.content).strip():  # the one-sentence note the coordinator writes before a tool call
                            yield {'type': 'thought', 'text': _text(message.content).strip()}
                        for call in message.tool_calls:
                            yield {'type': 'tool_call', 'agent': 'coordinator', 'name': call['name'], 'args': call['args']}
                    elif message.type == 'ai' and _text(message.content).strip():
                        shown = _text(message.content).strip()
                        if step == RELAY_STEP:
                            relayed = results
                        yield {'type': 'message', 'text': shown}
                    elif message.type == 'tool':
                        data = _json_or_text(message.content)
                        results.append((questions.get(message.tool_call_id, ''), data))
                        yield {'type': 'tool_result', 'agent': 'coordinator', 'name': message.name, 'data': data}
        if not waiting and shown is None:  # the turn ended with no reply and no question
            shown = SILENT_NOTICE
            yield {'type': 'error', 'message': SILENT_NOTICE}
        if relayed and not waiting:  # the person already has the answer: the box under it is extra, and never an error
            view = visual_agent.view_for(relayed, shown, screen, trace.config)
            if view:
                yield {'type': 'view', 'view': view}
        yield {'type': 'done', 'waiting': waiting}
    finally:
        location.release(thread_id)  # the position lives for one request only
        trace.finish(shown)

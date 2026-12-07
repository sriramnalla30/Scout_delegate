"""The answer agent: one model call, no tools, that answers a question about places already found in this chat, or about the chat.

The coordinator hands it only a question and search ids. The code reads the saved results itself and writes them as text
(app/answer_data.py), so they never pass through the coordinator, and a search is opened only when this chat's own scout results
name it. RelayAnswer then gives the answer to the person as written, without asking the coordinator's model to rewrite it."""
import json
import logging
from datetime import datetime, timezone
from functools import lru_cache

from groq import RateLimitError
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app import searches
from app.answer_data import search_block
from app.chat_results import json_of, latest_words, searches_in, text_of, transcript
from app.llm import backup_key, get_llm, retry_empty_reply, retry_middleware
from app.prompts import load_prompt

log = logging.getLogger('scout.answer')

MAX_SEARCHES = 2  # read for one question: more would not fit the free model's tokens per minute
GONE = 'I no longer have those search results. Tell me what to search for and I will search again.'
BUSY = 'I am getting too many requests right now. Please wait a minute and send your question again.'
COULD_NOT = 'I could not answer that just now. Please send your question again.'


@tool(return_direct=True)
def ask_scout(request: str) -> str:
    """Ask the scout agent to run a NEW map search when the saved results cannot answer the question and another search could: another
    kind of place near a listed place, or places near an address. request: the search in one line, "<kind of place> in <area> <city> near
    <the listed place's name>", with the area and city of that place's address, for example "pharmacies in Kondapur Hyderabad near Fitness
    Nation". Calling this is your whole reply: you are asked the same question again with the new results.
    Do not use it for the hours, phone, rating, rank or distance of places that are already listed."""
    return json.dumps({'search_again': request.strip()})


ASKING, AFTER_THE_SEARCH = 'The scout agent', 'After your new search'  # the two sections of prompts/answer.md of which one applies


def system_prompt(can_search: bool) -> str:
    """prompts/answer.md without the section that does not apply. An agent that has just had its search is not shown how to ask for one:
    reading those rules without the tool, it wrote the search sentence to the person as its answer."""
    head, *sections = load_prompt('answer').split('\n## ')
    left_out = AFTER_THE_SEARCH if can_search else ASKING
    return '\n## '.join([head, *(s for s in sections if not s.startswith(left_out))])


@lru_cache
def get_answer_agent(can_search: bool = False):
    """`can_search` gives the agent the ask_scout tool. It is given once in a turn (see can_search_again), so the two agents cannot loop."""
    return create_agent(get_llm('Answer agent: model call'), tools=[ask_scout] if can_search else [], system_prompt=system_prompt(can_search),
                        middleware=[retry_middleware(), retry_empty_reply(), backup_key()], name='Answer agent')


def search_request(messages) -> dict | None:
    """The answer agent's request for a new search since the person's newest message ({"search_again", "searches", ...}), or None.
    Answers to the app's own questions (ask_user, ask_browser) are not messages, so they stay in the same turn."""
    for message in reversed(messages):
        if getattr(message, 'type', None) == 'human':
            return None
        if getattr(message, 'type', None) == 'tool' and message.name == 'answer_agent':
            result = json_of(message.content)
            if result.get('status') == 'needs_search':
                return result
    return None


def can_search_again(messages) -> bool:
    """True unless, since the person's newest message, the answer agent already asked for a new search."""
    return search_request(messages) is None


def choose(found: list[dict], search_ids) -> list[dict]:
    """The searches to read: those of `found` (this chat's own, newest last) whose id was asked for, at most the newest
    MAX_SEARCHES. An id that is not in this chat is ignored; with none asked for, or none left, it is the newest search."""
    asked = set(search_ids or [])
    return [s for s in found if s['id'] in asked][-MAX_SEARCHES:] or found[-1:]


def _named(search: dict) -> str:
    count = search.get('count')
    places = '' if count is None else f' ({count} place{"" if count == 1 else "s"})'
    return f'"{search.get("query") or "an earlier search"}"{places}'


def build_input(question: str, messages, docs: list[dict], others: list[dict], now: datetime, screen: dict | None = None) -> str:
    """Everything the answer agent is given, as its one user message."""
    screen = screen or {}
    results = ([search_block(doc, number, now, screen.get(doc['id'])) for number, doc in enumerate(docs, 1)]
               or ['No search results in this chat yet.'])
    sections = [f'QUESTION (from the coordinator):\n{question}',
                f"THE PERSON'S OWN WORDS (latest message):\n{latest_words(messages)}",
                'EARLIER IN THIS CHAT:\n' + '\n'.join(transcript(messages)),
                'SAVED SEARCH RESULTS:\n' + '\n\n'.join(results)]
    if others:
        sections.append('Other searches in this chat, not included here: ' + '; '.join(_named(s) for s in others))
    asked = search_request(messages)
    if asked is not None:
        sections.append(f'THE SEARCH YOU ASKED FOR HAS RUN ("{asked.get("search_again") or ""}"): the last search above holds what it found. '
                        'Answer the question now, in words.')
    return '\n\n'.join(sections)


def _outcome(status: str, text: str, read: list[dict] | None = None) -> dict:
    return {'status': status, 'answer': text, 'searches': read or []}


def answer(question: str, messages, search_ids=None, now: datetime | None = None, screen: dict | None = None, can_search: bool = False) -> dict:
    """Answer one question from this chat's messages and saved searches: {"status": "answered" | "needs_search" | "gone" | "failed",
    "answer": the words for the person, "searches": [{"id", "query", "count"}] that were read}. It always has words to show, except with
    "needs_search": the saved results cannot answer, the answer is "" and "search_again" holds the search the scout agent should run
    (only when `can_search`). `screen` is what the person's page shows (app/screen.py): the places are numbered the way they see them."""
    try:
        found = searches_in(messages)
        chosen = choose(found, search_ids)
        loaded = [(search, doc) for search in chosen if (doc := searches.load(search['id']))]
        if chosen and not loaded:
            return _outcome('gone', GONE)
        read = [search['id'] for search, _ in loaded]
        text = build_input(question, messages, [doc for _, doc in loaded], [s for s in found if s['id'] not in read],
                           now or datetime.now(timezone.utc), screen)
        state = get_answer_agent(can_search).invoke({'messages': [{'role': 'user', 'content': text}]})
        used = [{'id': search['id'], 'query': doc['args']['query'], 'count': len(doc['places'])} for search, doc in loaded]
        last = state['messages'][-1]
        if getattr(last, 'type', None) == 'tool' and last.name == 'ask_scout':  # its whole reply was a request for a new search
            wanted = json_of(last.content).get('search_again')
            if isinstance(wanted, str) and wanted.strip():
                return {**_outcome('needs_search', '', used), 'search_again': wanted.strip()}
            log.warning('the answer agent asked the scout agent for a search the code could not read')
            return _outcome('failed', COULD_NOT)
        reply = text_of(last.content).replace('**', '').strip()  # the page shows the words as they are
    except RateLimitError:
        log.warning('the answer agent is rate-limited')
        return _outcome('failed', BUSY)
    except Exception as error:  # whatever broke, the person gets words and the turn ends normally
        log.warning('the answer agent failed: %s', type(error).__name__)
        return _outcome('failed', COULD_NOT)
    if not reply:
        log.warning('the answer agent replied with nothing')
        return _outcome('failed', COULD_NOT)
    return _outcome('answered', reply, used)


def _answer_in(message) -> str:
    reply = json_of(message.content).get('answer') if message.name == 'answer_agent' else None
    return reply.strip() if isinstance(reply, str) else ''


class RelayAnswer(AgentMiddleware):
    """When all the coordinator's last tool calls were answer_agent, the answers are the reply: the turn ends with them, and the
    coordinator's model is not called again (it would cost a call and could change the facts). If any other tool ran beside it,
    or a result holds no answer, the coordinator carries on as usual."""

    @hook_config(can_jump_to=['end'])
    def before_model(self, state, runtime):
        messages = state['messages']
        first = len(messages)
        while first and messages[first - 1].type == 'tool':
            first -= 1
        results = messages[first:]
        if not results or not first or messages[first - 1].type != 'ai':
            return None
        answers = [_answer_in(m) for m in results]
        if not all(answers):
            return None
        return {'messages': [AIMessage(content='\n\n'.join(answers))], 'jump_to': 'end'}


RELAY_STEP = f'{RelayAnswer.__name__}.before_model'  # the graph step whose message is the answer agent's own words


def relay_answer() -> RelayAnswer:
    return RelayAnswer()

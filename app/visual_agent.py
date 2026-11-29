"""The visualization agent: after the answer agent's words have reached the person, one model call decides whether a ready-made box
under them would help, which one, and for which places (prompts/visual.md).

It is given the question, the finished answer and, for each search the answer read, the places on the person's screen as "#n name"
with whether each has a phone and a website. It replies with a template and numbers; the code turns the numbers into place ids and
checks them, and the page draws the box from the stored search. It writes nothing to the person, so it cannot spoil the answer, and
whatever goes wrong here only means there is no box."""
import logging
import threading
from concurrent.futures import Future
from contextvars import copy_context
from functools import lru_cache
from typing import Literal

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.structured_output import ToolStrategy
from pydantic import BaseModel, Field

from app import config, searches
from app.answer_data import _clean, numbered
from app.llm import backup_key, get_llm, recover_structured_reply
from app.prompts import load_prompt

log = logging.getLogger('scout.visual')

LIMITS = {'pick': (1, 1), 'compare': (2, 4), 'call': (1, 5)}  # how many places each box takes
# The turn ends only after the box, and the person cannot send until it ends, so both are short: the box is extra.
TIMEOUT = 4   # seconds for one request to one key
DEADLINE = 6  # seconds the turn waits in all: the client's limit counts per key and per read, so it bounds nothing by itself


class Box(BaseModel):
    """The box to show under the answer, or none."""
    template: Literal['pick', 'compare', 'call', 'none'] = Field(description='which box, or "none"')
    search: int | None = Field(default=None, description='the number of the search the chosen places are in; null with "none"')
    places: list[int] | None = Field(default=None, description='the #n numbers of the chosen places in that search; null with "none"')


class NoBox(ValueError):
    """The model replied with something other than its one tool."""


class OneReply(AgentMiddleware):
    """One model call, whatever comes back. A forced tool call that does not come would otherwise be asked for again and again."""

    def wrap_model_call(self, request, handler):
        response = handler(request)
        if getattr(response, 'structured_response', None) is None:
            raise NoBox('no Box in the reply')
        return response


@lru_cache
def get_visual_agent():
    model = get_llm('Visualization agent: model call', model=config.VISUAL_MODEL, retries=0, timeout=TIMEOUT)
    return create_agent(model, tools=[], system_prompt=load_prompt('visual'), response_format=ToolStrategy(Box, handle_errors=False),
                        middleware=[OneReply(), recover_structured_reply(), backup_key(retries=0)], name='Visualization agent')


def _web_link(place: dict) -> bool:
    """A website the page can open: it makes links of http and https addresses only."""
    return str(place.get('website') or '').strip().lower().startswith(('http://', 'https://'))


def _phone(place: dict) -> bool:
    return bool(_clean((place.get('phone') or {}).get('display')))


def build_input(question: str, answer: str, listed: list[tuple[dict, list[dict]]]) -> str:
    """Everything the model is given, as its one user message. `listed` is each search read as (stored document, the places on the
    screen in their numbered order)."""
    lines = ['QUESTION:', question, '', 'ANSWER SHOWN TO THE PERSON:', answer, '', 'SEARCHES THE ANSWER READ:']
    for number, (doc, shown) in enumerate(listed, 1):
        lines.append(f'Search {number}: "{_clean(doc["args"]["query"])}"')
        lines += [f'#{n} {_clean(place["name"])} | {"has phone" if _phone(place) else "no phone"} | '
                  f'{"has website" if _web_link(place) else "no website"}' for n, place in enumerate(shown, 1)]
    return '\n'.join(lines)


def checked(box: Box, listed: list[tuple[dict, list[dict]]]) -> dict | None:
    """The view for the page, with place ids in place of numbers, or None when the box is "none" or does not fit its rules."""
    if box.template not in LIMITS or box.search is None or not 1 <= box.search <= len(listed):
        return None
    doc, shown = listed[box.search - 1]
    numbers = box.places or []
    fewest, most = LIMITS[box.template]
    if not fewest <= len(numbers) <= most or len(set(numbers)) != len(numbers) or not all(1 <= n <= len(shown) for n in numbers):
        return None
    chosen = [shown[n - 1] for n in numbers]
    if box.template == 'call' and not all(_phone(place) or _web_link(place) for place in chosen):
        return None
    return {'template': box.template, 'search_id': doc['id'], 'places': [place['id'] for place in chosen]}


def _searches_read(relayed: list[tuple[str, object]]) -> list[str]:
    """The ids of the searches the answers read, in the order read. Empty unless every relayed result is a real answer."""
    results = [result for _, result in relayed]
    if not all(isinstance(result, dict) and result.get('status') == 'answered' for result in results):
        return []
    read = [search for result in results if isinstance(result.get('searches'), list) for search in result['searches']]
    return list(dict.fromkeys(search['id'] for search in read if isinstance(search, dict) and isinstance(search.get('id'), str)))


def _within(seconds: float, work):
    """What work() returns, or TimeoutError after `seconds`. A call given up on is left to end on its own thread: it has no
    memory of the chat and writes nothing, so the next turn can start while it ends."""
    done = Future()
    context = copy_context()  # the trace settings travel with the call

    def run():
        try:
            done.set_result(context.run(work))
        except BaseException as error:  # handed to the thread that waits
            done.set_exception(error)

    threading.Thread(target=run, name='visual-agent', daemon=True).start()
    return done.result(seconds)


def view_for(relayed: list[tuple[str, object]], answer: str, screen: dict | None = None, run_config: dict | None = None) -> dict | None:
    """The box for one relayed answer: {"template", "search_id", "places": [ids]}, or None. Never raises.

    relayed: (question, result) of each answer_agent call the reply was relayed from. answer: the reply the person got.
    screen: what their page shows (app/screen.py), so the numbers here are the ones the answer used. run_config: the turn's
    trace settings, so the call is part of the same Langfuse trace."""
    try:
        listed = [(doc, numbered(doc['places'], (screen or {}).get(search_id))[0])
                  for search_id in _searches_read(relayed) if (doc := searches.load(search_id))]
        if not listed:
            return None
        question = '\n'.join(question for question, _ in relayed)
        asked = {'messages': [{'role': 'user', 'content': build_input(question, answer, listed)}]}
        state = _within(DEADLINE, lambda: get_visual_agent().invoke(asked, {**(run_config or {}), 'run_name': 'Visualization agent'}))
        return checked(state['structured_response'], listed)
    except Exception as error:  # a rate limit, a bad reply, anything: the person has their answer, so this is not their error
        log.warning('no box under the answer: the visualization agent failed (%s)', type(error).__name__)
        return None

"""Tools the agents can call.

ask_user       human-in-the-loop: pauses the graph and waits for the person's answer
ask_browser    pauses the graph and asks the person's browser for their position; it comes back as one sentence, never the numbers
geocode        turns "Area, City" into a map pin (latitude and longitude) by searching Google Maps
search_places  runs the Google Maps search (the gosom scraper) around that pin and stores the full results
scout_agent    runs the scout sub-agent (geocode, then search_places) and returns its structured result
answer_agent   hands a question about places already found in this chat to the answer sub-agent, whose reply goes to the person
"""
import logging
import math

from groq import APIError, RateLimitError
from langchain.tools import ToolRuntime
from langchain_core.tools import tool
from langgraph.config import get_config, get_stream_writer
from langgraph.types import interrupt

from app import location, maps_pin, searches

log = logging.getLogger('scout.tools')

MAX_KM_FROM_CITY = 50  # the longest real hop in the test set (Whitefield) was 18 km


@tool
def ask_user(question: str) -> str:
    """Ask the person ONE short question and wait for their answer.
    Use it to relay the question the scout agent asked. Returns the person's reply as text."""
    return str(interrupt({'question': question}))


@tool
def ask_browser() -> str:
    """Ask the person's browser for their current position: the person taps Allow and the device answers.
    Use it only when the scout agent says it needs the person's location (missing "location"), and once per request.
    It is not ask_user: ask_user asks the person a question in words, this asks the device.
    The app keeps the position; you never get it. Returns one sentence: "Position received.",
    "Position not available: <reason>." or "The person typed instead: <what they typed>."
    Whatever it returns, call scout_agent again with the original request plus that sentence."""
    return str(interrupt({'kind': 'browser'}))


def _km(a: dict, b: dict) -> float:
    rad = math.pi / 180
    h = math.sin((b['lat'] - a['lat']) * rad / 2) ** 2 + math.cos(a['lat'] * rad) * math.cos(b['lat'] * rad) * math.sin((b['lng'] - a['lng']) * rad / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


@tool
def geocode(area: str, city: str, country: str | None = 'India') -> dict:
    """Look up the map pin (latitude and longitude) of an area inside a city.
    Returns {"lat", "lng", "display_name", "km_from_city_centre"}, or {"error"} when the
    area is not found or lands far from the city (probably a different place with the same name)."""
    country = country or 'India'  # null is allowed so that Groq does not refuse the call; it means the default
    same = area.strip().lower() == city.strip().lower()
    hit, centre = maps_pin.lookup(f'{area}, {city}, {country}', f'{city}, {country}')
    if 'error' in hit:
        return {'error': f'no map location found for "{area}" in {city} ({hit["error"]})'}
    if not hit['exact'] and not same:  # Maps showed only a list of results: it does not know this name
        return {'error': f'no map location found for "{area}" in {city} (the map lookup did not recognise the name)'}
    if 'error' in centre:
        return {'error': f'could not locate {city} to check the result ({centre["error"]})'}
    gap = _km(hit, centre)
    if gap > MAX_KM_FROM_CITY:  # right name, wrong place: refuse rather than send people to another town
        return {'error': f'"{area}" matched a place {gap:.0f} km from {city}, probably a different place with the same name'}
    return {'lat': hit['lat'], 'lng': hit['lng'], 'display_name': hit['name'], 'km_from_city_centre': round(gap, 1)}


@tool(response_format='content_and_artifact')
def search_places(query: str, lat: float, lng: float, radius_m: int | None = None, lang: str | None = 'en') -> tuple[dict, dict]:
    """Search for the places a list query finds around a map pin, for example "gyms in Koramangala Bangalore".
    lat and lng are the pin that geocode returned. radius_m is set only when the person gave a distance.
    Returns {"search_id", "count", "top"} or {"error"}. The full results are stored and shown to the person by the app;
    you only get the count and the best few."""
    result = searches.perform(query, lat, lng, radius_m, lang or 'en')  # null means the default, as in geocode
    if not result['ok']:
        return {'error': result['message']}, result
    return {k: result[k] for k in ('search_id', 'count', 'cached', 'highlights', 'top')}, result


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return ''.join(b.get('text', '') for b in content if isinstance(b, dict))


def _thread_id() -> str | None:
    try:
        return (get_config().get('configurable') or {}).get('thread_id')
    except RuntimeError:  # called outside a graph run
        return None


def _log_stop(what: str, error: Exception) -> None:
    """A Groq error is the model's own failure and its type says enough. Anything else may be a bug, so its traceback is kept."""
    log.warning('%s stopped with %s', what, type(error).__name__, exc_info=None if isinstance(error, APIError) else error)


def _persons_newest_words(messages) -> str:
    """The text of the person's newest message in this chat, exactly as they wrote it ('' when there is none). An answer to a
    question the app asked is not a message: it comes back as the question tool's result, so this stays the message that started the request."""
    for message in reversed(messages or []):
        if getattr(message, 'type', None) == 'human':
            return _text(message.content).strip()
    return ''


@tool
def scout_agent(request: str, runtime: ToolRuntime) -> dict:
    """Hand a place request to the scout agent. It finds the map pin, searches for places and returns
    {"status": "ready" | "needs_input" | "failed", ...}. With ready it also returns what the search found
    (the app shows the full results). With needs_input it returns the question to ask the person.
    Pass everything the person said so far."""
    from app.scout_agent import complete, finalize, get_scout_agent, position_line, rescue, saved_searches  # imported here to avoid a circular import

    writer = get_stream_writer()  # lets the UI show what the sub-agent does inside this tool call
    # What the app knows about the person's position: the scout model is told one line about it, never the numbers.
    thread = _thread_id()
    position, device = location.state(thread), location.current(thread)
    line = position_line(position)
    # The scout is given the request AND the person's own newest message, copied by the code without reading it: the coordinator
    # rewrites the request and may lose a brand or a question on the way. The scout (a model) judges the meaning of the words.
    words = _persons_newest_words(runtime.state.get('messages'))
    given = f'Request: {request}' + (f"\nThe person's own words: {words}" if words else '') + (f'\n\n{line}' if line else '')
    seen, final = 0, {}
    error = None
    try:
        for state in get_scout_agent().stream({'messages': [{'role': 'user', 'content': given}]}, stream_mode='values'):
            for message in state['messages'][seen:]:
                if message.type == 'ai' and message.tool_calls:
                    for call in message.tool_calls:
                        if call['name'] != 'Report':  # the structured-output pseudo-tool is not a real step
                            writer({'agent': 'scout', 'kind': 'tool_call', 'name': call['name'], 'args': call['args']})
                elif message.type == 'tool' and message.name != 'Report':
                    writer({'agent': 'scout', 'kind': 'tool_result', 'name': message.name, 'content': _text(message.content)[:300]})
            seen = len(state['messages'])
            final = state
    except Exception as caught:  # a search that already ran must still reach the person
        _log_stop('the scout agent', caught)
        error = caught
    messages = final.get('messages', [])
    structured = final.get('structured_response')
    if error is None and structured is not None:
        # the report is checked against what the tools really did (the pin, the search) before anyone sees it
        try:
            result = complete(finalize(structured, position), messages,
                              notify=lambda args: writer({'agent': 'scout', 'kind': 'tool_call', 'name': 'search_places', 'args': args}), device=device)
        except Exception as caught:  # the check broke: what a search already stored must still reach the person
            _log_stop('checking the scout report', caught)
            result = rescue(messages)
            if result is None:
                raise
    else:
        result = rescue(messages)  # no report from the model: build it from the newest search that stored places
        if result is None:
            if error is None:
                problem = 'scout_agent returned no structured result'
            elif isinstance(error, RateLimitError):
                problem = 'the model is rate-limited right now; wait a minute and try again'
            elif isinstance(error, APIError):
                problem = 'the model could not finish the report; please send the message again'
            else:
                raise error
            result = {'status': 'failed', 'problem': problem}
    saved = saved_searches(messages)
    shown = (result.get('search') or {}).get('id')
    if any(s['id'] != shown for s in saved):  # searches the report does not point at are not lost either
        result = {**result, 'saved': saved}
    writer({'agent': 'scout', 'kind': 'result', 'data': result})
    return result


@tool
def answer_agent(question: str, runtime: ToolRuntime, search_ids: list[str] | None = None) -> dict:
    """Hand the answer agent a question about places already found in this chat, or about this chat. It reads the saved search
    results itself and its reply goes straight to the person. question: the person's question in one sentence that stands on its own.
    search_ids: the search.id of each search it is about; leave it out for the newest one."""
    from app.answer_agent import answer, can_search_again  # imported here, like the scout agent, to avoid a circular import

    # what the person's page shows comes with this request (coordinator.stream_events), never from the model
    messages = runtime.state['messages']
    return answer(question, messages, search_ids, screen=(runtime.config.get('configurable') or {}).get('screen'), can_search=can_search_again(messages))

"""Live check of the coordinator's routing and the answer agent against the real model (needs GROQ_API_KEY). Not part of the offline tests.

    python tests/live_answer_scenarios.py          # every scenario
    python tests/live_answer_scenarios.py 1 3      # only these

Each scenario is a chat of its own. Most start from a seeded one: a finished search of six made-up gyms, so nothing is scraped. Where a
new search is the right answer, the turn is stopped at that first tool call, before anything is searched. The free model allows 8,000
tokens a minute (the same quota production uses), so there is a 20 second pause between scenarios. Data goes to a temporary folder
and tracing is off.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

DATA = tempfile.mkdtemp(prefix='scout-live-answer-')
os.environ['SCOUT_DATA_DIR'] = DATA
os.environ['LANGFUSE_TRACING'] = 'false'
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

from app import places, searches  # noqa: E402
from app.answer_data import on_screen  # noqa: E402
from app.coordinator import get_checkpointer, get_coordinator, stream_events  # noqa: E402

PAUSE = 20
ARGS = {'query': 'gyms in Kondapur Hyderabad', 'lat': 17.4615, 'lng': 78.3688, 'radius_m': None, 'lang': 'en'}
REQUEST = 'gyms in Kondapur Hyderabad'


def gym(i, name, hours, rating, reviews, phone):
    return {'data_id': f'0x1:0x{i:x}', 'title': name, 'category': 'Gym', 'address': f'Plot {i}, Main Road, Kondapur, Hyderabad 500084',
            'latitude': ARGS['lat'] + i * 0.002, 'longitude': ARGS['lng'], 'review_rating': rating, 'review_count': reviews,
            'phone': phone, 'timezone': 'Asia/Kolkata', 'open_hours': {day: [hours] for day in places.DAYS}}


GYMS = [gym(1, 'Iron Temple Gym', '6 am-10 pm', 4.9, 820, '098480 11223'),
        gym(2, 'Lakeside Fitness', '7 am-9 pm', 4.7, 560, '090000 45678'),
        gym(3, 'Sunrise Strength Club', '4:30 am-9 pm', 4.4, 210, '099890 77341'),
        gym(4, 'Metro Muscle Studio', '8 am-11 pm', 4.3, 150, '091210 66554'),
        gym(5, 'Corner Barbell Room', '9 am-8 pm', 4.1, 60, ''),
        gym(6, 'Green Park Gym', '5:30 am-10:30 pm', 3.9, 35, '097010 33882')]
EARLIEST = 'sunrise'


def seed(thread):
    """A chat that has already searched: the request, the scout agent's report pointing to a saved search, and the reply."""
    doc = {'id': 's' + uuid.uuid4().hex[:12], 'created_at': time.time(), **places.build(GYMS, ARGS, 1)}
    searches.save(doc, searches.cache_key(ARGS))
    ran = searches.outcome(doc, cached=False)
    report = {'status': 'ready', 'business_type': 'gyms', 'area': 'Kondapur', 'city': 'Hyderabad', 'missing': [], 'question': None,
              'problem': None, 'use_device_location': False, 'args': ARGS,
              'search': {'id': doc['id'], **{k: ran[k] for k in ('count', 'cached', 'elapsed_ms', 'highlights', 'top')}}}
    call = {'name': 'scout_agent', 'args': {'request': REQUEST}, 'id': 'call_seed', 'type': 'tool_call'}
    get_coordinator().update_state({'configurable': {'thread_id': thread}}, {'messages': [
        HumanMessage(REQUEST), AIMessage(content='', tool_calls=[call]),
        ToolMessage(content=json.dumps(report), name='scout_agent', tool_call_id='call_seed'),
        AIMessage(f'Found 6 gyms in Kondapur, Hyderabad. The best is {ran["highlights"]["best"]["name"]}.')]}, as_node='model')
    return doc


def run(thread, text, stop_at_first_call=False):
    """One turn: the tools the coordinator called, and what the person was told."""
    calls, replies = [], []
    events = stream_events(thread, text)
    for event in events:
        if event['type'] == 'tool_call':
            calls.append(event['name'])
            if stop_at_first_call:
                break
        elif event['type'] in ('message', 'interrupt', 'error'):
            replies.append(event.get('text') or event.get('question') or event.get('message') or '')
    events.close()
    reply = ' '.join(replies)
    if reply:
        print(f'  reply: {reply}')
    return calls, reply


def check(label, ok, detail=''):
    print(f"  [{'PASS' if ok else 'FAIL'}] {label} {detail}")
    return ok


def only_answer(calls):
    return check('only answer_agent', calls == ['answer_agent'], str(calls))


def earliest(thread, doc):
    calls, reply = run(thread, 'which one opens earliest?')
    return [only_answer(calls), check('the reply names the earliest', EARLIEST in reply.lower())]


def phone(thread, doc):
    second = on_screen(doc['places'])[1]
    last = re.sub(r'\D', '', second['phone']['display'])[-5:]
    calls, reply = run(thread, 'what is the phone number of the second one?')
    return [only_answer(calls), check(f'the reply holds the number of {second["name"]}', last in re.sub(r'\D', '', reply))]


def parking(thread, doc):
    calls, reply = run(thread, 'which of these has parking?')
    said = reply.lower().replace('’', "'")
    missing = ('not include', "n't include", 'not listed', 'not mention', 'not say', "n't say", 'not provide', 'no parking information', 'no information')
    return [only_answer(calls), check('the reply says it is not in the results', any(words in said for words in missing))]


def cafes(thread, doc):
    calls, _ = run(thread, 'any cafes there?', stop_at_first_call=True)
    return [check('a new search goes to the scout agent', calls[:1] == ['scout_agent'], str(calls))]


def off_topic(thread, doc):
    calls, reply = run(thread, 'what is 2 plus 2?')
    return [check('no tools', not calls, str(calls)), check('the fixed reply', 'not a general assistant' in reply.lower())]


def advice(thread, doc):
    calls, reply = run(thread, 'how do I choose a good gym?')
    return [check('no tools', not calls, str(calls)), check('asks for more', 'tell me more' in reply.lower())]


def new_question(thread, doc):
    calls, _ = run(thread, 'which gym in Kondapur Hyderabad opens earliest?', stop_at_first_call=True)
    return [check('nothing to answer from, so it searches first', calls[:1] == ['scout_agent'], str(calls))]


def greeting(thread, doc):
    calls, reply = run(thread, 'hello')
    return [check('no tools', not calls, str(calls)), check('replied', bool(reply))]


# number -> (what it shows, starts from a seeded chat, the scenario)
SCENARIOS = {1: ('earliest opening', True, earliest), 2: ('a phone number', True, phone), 3: ('something the results lack', True, parking),
             4: ('another kind of place', True, cafes), 5: ('not about this app', True, off_topic), 6: ('general advice, new chat', False, advice),
             7: ('a question with nothing searched yet', False, new_question), 8: ('a greeting', False, greeting)}


def main(numbers):
    results = []
    for position, number in enumerate(numbers):
        if position:
            time.sleep(PAUSE)
        title, seeded, scenario = SCENARIOS[number]
        print(f'{number}. {title}')
        thread = uuid.uuid4().hex
        try:
            results += scenario(thread, seed(thread) if seeded else None)
        except Exception as error:  # one failed scenario (a rate limit, for one) must not hide the others
            results.append(check('the turn finished', False, f'{type(error).__name__}: {error}'))
    print(f'\n{sum(results)}/{len(results)} checks passed')
    return 0 if all(results) else 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')  # replies can be in any language
    try:
        code = main([int(a) for a in sys.argv[1:]] or list(SCENARIOS))
    finally:
        if get_checkpointer.cache_info().currsize:
            get_checkpointer().conn.close()  # Windows cannot delete an open file
        shutil.rmtree(DATA, ignore_errors=True)
    sys.exit(code)

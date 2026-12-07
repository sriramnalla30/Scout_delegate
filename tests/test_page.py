"""Offline tests for the page's own rules (static/*.js), run for real in node: what is sent as "on screen", when the split
view opens, the thinking line's words, which boxes may be drawn, and how app.js hands events to those parts. Drawing and
layout are checked in a browser, not here. No network.

    python -m unittest discover -s tests -v
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / 'static'


def source(file):
    return (STATIC / file).read_text('utf-8')


def function(file, name):
    """One top-level `function name(` (or `async function name(`) of a page script: its first line when it closes there,
    otherwise up to the closing brace in the first column."""
    text = source(file)
    start = re.search(rf'^(?:async )?function {name}\(', text, re.M)
    if not start:
        raise AssertionError(f'static/{file} has no function {name}')
    rest = text[start.start():]
    first = rest.split('\n', 1)[0]
    if first.count('{') == first.count('}') > 0:
        return first
    return re.match(r'.*?^}', rest, re.M | re.S).group(0)


def constant(file, name):
    found = re.search(rf'^const {name} = .*?;[ \t]*(?://[^\n]*)?$', source(file), re.M | re.S)
    if not found:
        raise AssertionError(f'static/{file} has no constant {name}')
    return found.group(0)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Node(unittest.TestCase):
    def node(self, code, body):
        """Run `code`, then `body` (an async function body), and return what it returns."""
        script = (f'{code}\n;(async () => {{ {body} }})().then(value => process.stdout.write(JSON.stringify(value === undefined ? null : value)))'
                  '.catch(error => { console.error(error); process.exit(1); });')
        done = subprocess.run(['node'], input=script, capture_output=True, text=True, encoding='utf-8')  # on stdin: any length
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)


# ---- what is on screen (static/places.js) ---------------------------------------------------------------------------

def listing(search, seq, ids, panel=False):
    return {'search': search, 'seq': seq, 'ids': ids, 'panel': panel}


class OnScreen(Node):
    def screen(self, *lists):
        return self.node(function('places.js', 'screenOf'), f'return screenOf({json.dumps(lists)});')

    def test_each_search_gives_its_visible_places_in_numbered_order(self):
        self.assertEqual(self.screen(listing('sa', 1, ['p3', 'p1']), listing('sb', 2, ['p9'])), {'sb': ['p9'], 'sa': ['p3', 'p1']})

    def test_nothing_listed_means_no_screen_at_all(self):
        self.assertIsNone(self.screen())
        self.assertIsNone(self.screen(listing('sa', 1, [])))

    def test_a_search_listed_twice_uses_the_newest(self):
        self.assertEqual(self.screen(listing('sa', 2, ['new']), listing('sa', 1, ['old'])), {'sa': ['new']})
        self.assertEqual(self.screen(listing('sa', 1, ['old']), listing('sa', 2, ['new'])), {'sa': ['new']})

    def test_a_search_listed_twice_uses_the_one_in_the_panel(self):
        self.assertEqual(self.screen(listing('sa', 1, ['panel'], panel=True), listing('sa', 2, ['inline'])), {'sa': ['panel']})

    def test_a_list_showing_no_places_is_left_out_and_an_older_copy_does_not_stand_in(self):
        self.assertEqual(self.screen(listing('sa', 2, []), listing('sa', 1, ['old']), listing('sb', 3, ['p1'])), {'sb': ['p1']})

    def test_it_stays_within_what_the_server_takes_keeping_the_panel_and_the_newest(self):
        many = [listing(f's{n:02d}', n, [f'p{i}' for i in range(250)]) for n in range(1, 15)]
        many[0]['panel'] = True
        out = self.node(function('places.js', 'screenOf'), f'return screenOf({json.dumps(many)});')
        self.assertEqual(list(out), ['s01'] + [f's{n:02d}' for n in range(14, 5, -1)])
        self.assertEqual({len(ids) for ids in out.values()}, {200})


class PlaceList(Node):
    def kept(self, place, filters, category=None):
        code = constant('places.js', 'FILTERS') + '\n' + function('places.js', 'unhide')
        return self.node(code, f'return unhide({json.dumps(place)}, {json.dumps(filters)}, {json.dumps(category)});')

    def test_only_the_filters_that_hide_the_place_are_dropped(self):
        place = {'live': {'open': False}, 'phone': {'e164': '+911'}, 'website': '', 'categories': ['Gym']}
        self.assertEqual(self.kept(place, ['open', 'phone'], 'Gym'), {'filters': ['phone'], 'category': 'Gym'})
        self.assertEqual(self.kept(place, ['web'], 'Yoga studio'), {'filters': [], 'category': None})
        self.assertEqual(self.kept(place, [], None), {'filters': [], 'category': None})

    def href(self, address):
        code = ('const el = (tag, text, cls) => ({ tag, text, cls });\n' + function('places.js', 'link'))
        return self.node(code, f'return link({json.dumps(address)}, "x");')

    def test_links_are_only_web_and_phone_links(self):
        self.assertEqual(self.href('https://example.in/a')['href'], 'https://example.in/a')
        self.assertEqual(self.href('tel:+919876543210')['href'], 'tel:+919876543210')
        self.assertNotIn('target', self.href('tel:+919876543210'))  # a phone link does not open a new tab
        for bad in ('javascript:alert(1)', 'data:text/html,x', '//example.in', ''):
            self.assertNotIn('href', self.href(bad))


# ---- the split view (static/panel.js) -------------------------------------------------------------------------------

class SplitView(Node):
    def run_view(self, narrow, *happenings, lists=1):
        code = function('panel.js', 'nextView') + '\n' + function('panel.js', 'shownAs')
        body = (f'let v = {{ narrow: {json.dumps(narrow)}, wanted: false, sheet: false }};'
                f'for (const what of {json.dumps(happenings)}) v = nextView(v, what);'
                f'return shownAs(v, {lists});')
        return self.node(code, body)

    def test_nothing_shows_until_an_answer_reads_a_search(self):
        self.assertEqual(self.run_view(False), {'split': False, 'sheet': False})
        self.assertEqual(self.run_view(False, 'answer'), {'split': True, 'sheet': False})

    def test_close_goes_to_one_column_and_the_button_or_the_next_answer_opens_it_again(self):
        self.assertEqual(self.run_view(False, 'answer', 'close'), {'split': False, 'sheet': False})
        self.assertEqual(self.run_view(False, 'answer', 'close', 'open'), {'split': True, 'sheet': False})
        self.assertEqual(self.run_view(False, 'answer', 'close', 'answer'), {'split': True, 'sheet': False})

    def test_a_new_search_returns_to_one_column(self):
        self.assertEqual(self.run_view(False, 'answer', 'clear'), {'split': False, 'sheet': False})
        self.assertEqual(self.run_view(True, 'answer', 'open', 'clear'), {'split': False, 'sheet': False})

    def test_a_narrow_screen_never_splits_and_shows_a_sheet_only_when_asked(self):
        self.assertEqual(self.run_view(True, 'answer'), {'split': False, 'sheet': False})
        self.assertEqual(self.run_view(True, 'answer', 'open'), {'split': False, 'sheet': True})
        self.assertEqual(self.run_view(True, 'answer', 'open', 'close'), {'split': False, 'sheet': False})
        self.assertEqual(self.run_view(True, 'answer', 'open', 'answer'), {'split': False, 'sheet': True})

    def test_changing_width(self):
        self.assertEqual(self.run_view(False, 'answer', 'narrow'), {'split': False, 'sheet': False})  # no sheet jumps up by itself
        self.assertEqual(self.run_view(False, 'answer', 'narrow', 'wide'), {'split': True, 'sheet': False})
        self.assertEqual(self.run_view(True, 'answer', 'open', 'wide'), {'split': True, 'sheet': False})
        self.assertEqual(self.run_view(False, 'answer', 'close', 'narrow', 'wide'), {'split': False, 'sheet': False})

    def test_an_empty_panel_is_never_shown(self):
        self.assertEqual(self.run_view(False, 'answer', lists=0), {'split': False, 'sheet': False})
        self.assertEqual(self.run_view(True, 'open', lists=0), {'split': False, 'sheet': False})

    def read(self, data):
        return self.node(function('panel.js', 'readBy'), f'return readBy({json.dumps(data)});')

    def test_only_a_real_answer_that_read_searches_counts(self):
        two = [{'id': 'sa', 'query': 'gyms', 'count': 6}, {'id': 'sb', 'query': 'cafes', 'count': 2}]
        self.assertEqual(self.read({'status': 'answered', 'searches': two}), ['sa', 'sb'])
        for other in ({'status': 'answered', 'searches': []}, {'status': 'failed', 'searches': two}, {'status': 'gone', 'searches': []},
                      {'status': 'answered'}, 'Error: something', None):
            self.assertEqual(self.read(other), [], other)

    def test_the_button_that_stands_for_a_list(self):
        code = function('panel.js', 'listLabel')
        self.assertEqual(self.node(code, 'return [listLabel(20, "gyms in Kondapur"), listLabel(1, "yoga"), listLabel(undefined, "x")];'),
                         ['20 places · gyms in Kondapur', '1 place · yoga', 'Places · x'])

    def test_the_thinking_line_says_what_was_done(self):
        code = function('panel.js', 'lineTitle')
        body = ('return [lineTitle({done: false, rows: []}), lineTitle({done: false, rows: [["a"], ["Reading the results"]]}),'
                'lineTitle({done: true, read: true, rows: []}), lineTitle({done: true, read: false, rows: []}),'
                'lineTitle({done: true, read: true, failed: true, rows: []})];')
        self.assertEqual(self.node(code, body), ['Working on it', 'Reading the results', 'Checked your saved places', 'Worked out a reply',
                                                 'Something went wrong'])


# ---- the boxes under an answer (static/boxes.js) --------------------------------------------------------------------

DOC = {'id': 'sa', 'places': [{'id': f'p{n}', 'name': f'Place {n}'} for n in range(1, 8)]}


class Boxes(Node):
    def chosen(self, template, places, doc=DOC, search='sa'):
        code = constant('boxes.js', 'LIMITS') + '\n' + function('boxes.js', 'boxPlaces')
        view = {'template': template, 'search_id': search, 'places': places}
        out = self.node(code, f'return boxPlaces({json.dumps(view)}, {json.dumps(doc)});')
        return None if out is None else [p['id'] for p in out]

    def test_each_template_takes_its_own_number_of_places_in_the_order_given(self):
        self.assertEqual(self.chosen('pick', ['p3']), ['p3'])
        self.assertEqual(self.chosen('compare', ['p4', 'p2']), ['p4', 'p2'])
        self.assertEqual(len(self.chosen('compare', ['p1', 'p2', 'p3', 'p4'])), 4)
        self.assertEqual(self.chosen('call', ['p5']), ['p5'])
        self.assertEqual(len(self.chosen('call', ['p1', 'p2', 'p3', 'p4', 'p5'])), 5)

    def test_wrong_counts_unknown_templates_and_missing_ids_draw_nothing(self):
        for template, places in (('pick', []), ('pick', ['p1', 'p2']), ('compare', ['p1']), ('compare', ['p1', 'p2', 'p3', 'p4', 'p5']),
                                 ('call', []), ('call', ['p1', 'p2', 'p3', 'p4', 'p5', 'p6']), ('table', ['p1']), ('toString', ['p1']),
                                 ('pick', ['nope']), ('compare', ['p1', 'nope']), ('compare', ['p1', 'p1']), ('pick', 'p1')):
            self.assertIsNone(self.chosen(template, places), (template, places))

    def test_a_missing_search_draws_nothing(self):
        self.assertIsNone(self.chosen('pick', ['p1'], doc=None))
        self.assertIsNone(self.chosen('pick', ['p1'], doc={'error': 'Search not found.'}))
        self.assertIsNone(self.chosen('pick', ['p1'], search='sb'))  # not the search that was asked for

    def test_only_web_and_phone_links_are_made(self):
        code = function('boxes.js', 'webLink') + '\n' + function('boxes.js', 'phoneLink')
        body = ('return [webLink("https://a.in"), webLink("HTTP://a.in"), webLink("javascript:alert(1)"), webLink(undefined),'
                'phoneLink({e164: "+919876543210"}), phoneLink({e164: "+91 98765-43210"}), phoneLink({e164: "x;alert(1)"}), phoneLink(null)];')
        self.assertEqual(self.node(code, body), ['https://a.in', 'HTTP://a.in', '', '', 'tel:+919876543210', 'tel:+919876543210', '', ''])


# ---- how app.js uses them -------------------------------------------------------------------------------------------

QUIET = ('const calls = []; const think = () => {}; const answeredDevice = () => {};'
         'const explainCall = () => ["t"], explainAnswer = () => ["a"], explainScout = () => ["s"];'
         'let askMissing = [], turnWork = "", lastType = "", askingStep = null;'
         'const addResult = () => { calls.push(["addResult"]); }; const showBox = view => { calls.push(["box", view]); };'
         'const hideTyping = () => {};')
PANEL = ('const Panel = { newSearch: () => calls.push(["newSearch"]), answered: d => calls.push(["answered", d]),'
         ' finish: () => calls.push(["finish"]) };')


class Events(Node):
    def handled(self, event, panel=PANEL):
        return self.node(QUIET + panel + function('app.js', 'handle'), f'await handle({json.dumps(event)}); return calls;')

    def test_a_new_search_returns_to_one_column(self):
        event = {'type': 'tool_call', 'name': 'scout_agent', 'args': {'request': 'cafes'}}
        self.assertEqual(self.handled(event), [['newSearch']])
        self.assertEqual(self.handled({**event, 'name': 'answer_agent'}), [])

    def test_the_answer_result_is_handed_to_the_split_view(self):
        data = {'status': 'answered', 'answer': 'x', 'searches': [{'id': 'sa'}]}
        self.assertEqual(self.handled({'type': 'tool_result', 'name': 'answer_agent', 'data': data}), [['answered', data]])

    def test_the_end_of_a_turn_finishes_the_thinking_line(self):
        self.assertEqual(self.handled({'type': 'done', 'waiting': False}, PANEL + 'let waiting; const thinkDone = () => {};'), [['finish']])

    def test_a_view_event_draws_its_box(self):
        view = {'template': 'pick', 'search_id': 'sa', 'places': ['p1']}
        self.assertEqual(self.handled({'type': 'view', 'view': view}), [['box', view]])

    def test_the_page_still_works_without_the_split_view(self):
        self.assertEqual(self.handled({'type': 'tool_call', 'name': 'scout_agent', 'args': {'request': 'x'}}, ''), [])

    def box(self, setup):
        code = ('const drawn = []; const Boxes = { show: (view, under) => { drawn.push([view, under]); return Promise.resolve(false); } };'
                'const api = () => {}, scrollDown = () => {}, showInList = () => {}; let live = false;' + setup + function('app.js', 'showBox'))
        return self.node(code, 'await showBox({template: "pick"}); await showBox({template: "call"}); return drawn;')

    def test_one_box_goes_under_the_reply_it_follows(self):
        self.assertEqual(self.box('let lastReply = "reply";'), [[{'template': 'pick'}, 'reply']])

    def test_no_reply_means_no_box(self):
        self.assertEqual(self.box('let lastReply = null;'), [])


class ShowInTheList(Node):
    """The button of a box."""
    CODE = ('const calls = []; const host = (search, name) => ({ dataset: { search }, showPlace: id => calls.push([name, id]) });'
            'const hosts = [host("sa", "older"), host("sa", "newest"), host("sb", "other")];'
            'const document = { querySelectorAll: () => hosts };')

    def shown(self, setup, search='sa'):
        return self.node(self.CODE + setup + function('app.js', 'showInList'), f'showInList({{id: "{search}"}}, "p2", "button"); return calls;')

    def test_the_split_view_shows_the_place(self):
        self.assertEqual(self.shown('const Panel = { reveal: (doc, id, from) => calls.push([doc.id, id, from]) };'), [['sa', 'p2', 'button']])

    def test_without_the_split_view_the_newest_list_in_the_chat_shows_it(self):
        self.assertEqual(self.shown(''), [['newest', 'p2']])
        self.assertEqual(self.shown('', search='sz'), [])  # no list of that search: nothing to do


class ReplyText(Node):
    def shown(self, text, with_reply=False):
        code = ('const made = []; const el = (tag, words, cls) => { const e = { textContent: words || "", append() {} }; made.push(e); return e; };'
                'const started = () => {}, head = () => ({}), replyHead = () => {}, askHead = () => {}, scrollDown = () => {};'
                'const $ = () => ({ append() {} }); let live = false, lastReply; const REDUCED = false;'
                + (with_reply and 'const Reply = { render: (target, words) => { target.textContent = "[reply.js] " + words; } };' or '') + function('app.js', 'addBot'))
        return self.node(code, f'await addBot({json.dumps(text)}); return made[1].textContent;')  # [0] is the message, [1] its bubble

    def test_the_models_unbreakable_spaces_and_hyphens_do_not_split_words(self):
        # the model joins words with them, so a long list became one run that the narrow chat of the split view cut mid-word
        self.assertEqual(self.shown('Asian\u202frestaurant,\u00a0Pan\u2011Asian food\nclosed'), 'Asian restaurant, Pan-Asian food\nclosed')

    def test_other_odd_spaces_and_invisible_marks_do_not_reach_the_screen(self):
        # a thin space, a figure space, a soft hyphen and zero-width marks show as boxes or gaps in some fonts
        self.assertEqual(self.shown('Gold\u2009Gym\u2007Vijayawada\u00adx\u200bpha\ufeffrmacy'), 'Gold Gym Vijayawadaxpharmacy')

    def test_the_reply_goes_through_reply_js_which_draws_lists_and_bold_words(self):
        self.assertEqual(self.shown('- a\n- b', with_reply=True), '[reply.js] - a\n- b')

    def test_the_reply_still_shows_when_reply_js_did_not_load(self):
        self.assertEqual(self.shown('- a\n- b', with_reply=False), '- a\n- b')


SENDING = '''
const log = []; let busy = false, locked = false, threadId = 'thread123';
const cancelLocating = () => {}, record = () => {}, save = () => {}, renderHistory = () => {}, addUser = () => {}, autosize = () => {},
  setBusy = () => {}, showTyping = () => {}, typedStep = () => {};
let current = { id: 'thread123' };
const box = { value: 'hello' }; const $ = () => box;
class CustomEvent { constructor(type) { this.type = type; } }
const document = { dispatchEvent: e => log.push([e.type, box.value]) };
const stream = async body => log.push(['stream', body]);
'''


class Sending(Node):
    def send(self, setup, text):
        return self.node(SENDING + setup + function('app.js', 'send'), f'await send({json.dumps(text)}); return log;')

    def test_an_accepted_message_tells_the_car_before_the_box_is_emptied(self):
        self.assertEqual(self.send('', 'hello'), [['scout:sent', 'hello'], ['stream', {'thread_id': 'thread123', 'message': 'hello'}]])

    def test_a_refused_message_tells_nothing(self):
        self.assertEqual(self.send('busy = true;', 'hello'), [])
        self.assertEqual(self.send('locked = true;', 'hello'), [])
        self.assertEqual(self.send('', '   '), [])

    def posted(self, places):
        code = ('const sent = []; ' + places
                + 'const api = async (path, options) => { sent.push([path, JSON.parse(options.body)]); throw Error("stop here"); };'
                'const onEvent = () => {}, save = () => {}, renderHistory = () => {}, setBusy = () => {}; let draining = null;'
                'const working = new Map(); let signIns = 0, threadId = "t";'
                + function('app.js', 'stream'))
        return self.node(code, 'await stream({thread_id: "t", location_error: "denied"}, {id: "t"}); return sent;')

    def test_every_post_carries_what_is_on_screen(self):
        out = self.posted('const Places = { screen: () => ({ sa: ["p2", "p1"] }) };')
        self.assertEqual(out, [['/api/chat', {'thread_id': 't', 'location_error': 'denied', 'screen': {'sa': ['p2', 'p1']}}]])

    def test_the_key_is_left_out_when_nothing_is_listed(self):
        for places in ('const Places = { screen: () => undefined };', ''):
            self.assertEqual(self.posted(places), [['/api/chat', {'thread_id': 't', 'location_error': 'denied'}]])


class Queue(Node):
    def test_no_typing_dots_before_a_box(self):
        code = ('const log = []; const REDUCED = true, PAUSE = {}; let live = false, draining = null;'
                'const queue = [{type: "message"}, {type: "view"}, {type: "tool_call"}, {type: "done"}];'
                'const sleep = async () => {}, showTyping = () => log.push("dots"), hideTyping = () => {}, handle = async ev => log.push(ev.type);'
                + function('app.js', 'drain'))
        self.assertEqual(self.node(code, 'await drain(); return log;'), ['message', 'view', 'dots', 'tool_call', 'done'])


if __name__ == '__main__':
    unittest.main()

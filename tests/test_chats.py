"""Offline tests for keeping chats apart (static/app.js), the whole script run in node against a pretend page and server
(tests/fake_page.js). The first test replays what a person reported on 1 December 2026: a new chat started while another
was still working showed the other chat's results, and the answer typed in the first chat was gone. No network.

    python -m unittest discover -s tests -v
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = (HERE / 'fake_page.js').read_text('utf-8')

# one reply that asks for the area, one that finds places
ASKS = '''[{type: 'tool_call', name: 'scout_agent', args: {request: 'gyms in Bangalore'}},
  {type: 'tool_result', name: 'scout_agent', data: {status: 'needs_input', missing: ['area']}},
  {type: 'interrupt', question: 'Which area in Bangalore?'}, {type: 'done', waiting: true}]'''
SEARCHING = '''{type: 'tool_call', name: 'scout_agent', args: {request: 'gyms in Bangalore, area Koramangala'}}'''
FOUND = '''[{type: 'tool_result', name: 'scout_agent', data: {status: 'ready', args: {query: 'gyms'}, search: {count: 20}}},
  {type: 'message', text: 'I found 20 gyms in Koramangala.'}, {type: 'done', waiting: false}]'''
NEAR = '''[{type: 'tool_call', name: 'scout_agent', args: {request: 'gyms near me'}},
  {type: 'interrupt', question: 'Which city are you in?'}, {type: 'done', waiting: true}]'''
A, B = 'chat00000002', 'chat00000003'  # the first two chats of the signed-in person (the page makes one id before sign-in)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Chats(unittest.TestCase):
    def run_page(self, body):
        """The page with a signed-in person, then `body` (an async function body); returns what it returns."""
        script = (PAGE + (HERE.parent / 'static' / 'app.js').read_text('utf-8') +
                  f"\n;(async () => {{ await person.signsInAs('first'); {body} }})()"
                  '.then(v => { process.stdout.write(JSON.stringify(v === undefined ? null : v)); process.exit(0); })'
                  '.catch(error => { console.error(error); process.exit(1); });')
        done = subprocess.run(['node'], input=script, capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_one_chat_alone_saves_what_was_typed_and_what_came_back(self):
        out = self.run_page(f'''await person.types('gyms in Bangalore'); await arrives(0, ...{ASKS}); await ends(0);
            return {{typed: typed('{A}'), said: said('{A}'), page: page()}};''')
        self.assertEqual((out['typed'], out['said']), (['gyms in Bangalore'], ['Which area in Bangalore?']))
        self.assertIn('Which area in Bangalore?', out['page']['text'])
        self.assertFalse(out['page']['sendOff'])

    def test_a_new_chat_started_while_the_first_is_working_keeps_both_apart(self):
        out = self.run_page(f'''await person.types('gyms in Bangalore'); await arrives(0, ...{ASKS}); await ends(0);
            await person.types('Koramangala'); await arrives(1, {SEARCHING});
            await person.newChat(); await person.types('gyms near me');
            await arrives(1, ...{FOUND}); await ends(1);
            await arrives(2, ...{NEAR}); await ends(2);
            const second = page().text, a = {{typed: typed('{A}'), said: said('{A}')}}, b = {{typed: typed('{B}'), said: said('{B}')}};
            await person.opens('{A}');
            return {{a, b, second, first: page(), sent: server.streams.map(s => s.body.thread_id)}};''')
        self.assertEqual(out['a'], {'typed': ['gyms in Bangalore', 'Koramangala'], 'said': ['Which area in Bangalore?', 'I found 20 gyms in Koramangala.']})
        self.assertEqual(out['b'], {'typed': ['gyms near me'], 'said': ['Which city are you in?']})
        self.assertNotIn('Koramangala', out['second'])
        self.assertIn('gyms near me', out['second'])
        self.assertIn('Koramangala', out['first']['text'])
        self.assertIn('I found 20 gyms in Koramangala.', out['first']['text'])
        self.assertNotIn('gyms near me', out['first']['text'])
        self.assertEqual(out['sent'], [A, A, B])

    def test_a_message_is_saved_as_soon_as_it_is_sent(self):
        self.assertEqual(self.run_page(f"await person.types('gyms in Bangalore'); return typed('{A}');"), ['gyms in Bangalore'])

    def test_a_chat_still_working_shows_its_progress_when_reopened_and_goes_on(self):
        out = self.run_page(f'''await person.types('gyms in Koramangala'); await arrives(0, {SEARCHING});
            await person.newChat(); const fresh = page();
            await person.opens('{A}'); const back = page();
            await person.types('and yoga'); const refused = server.streams.length;
            await arrives(0, ...{FOUND}); await ends(0);
            return {{fresh, back, refused, after: page(), typed: typed('{A}')}};''')
        self.assertEqual(out['fresh'], {'text': '', 'sendOff': False})
        self.assertIn('gyms in Koramangala', out['back']['text'])
        self.assertTrue(out['back']['sendOff'])
        self.assertEqual(out['refused'], 1)  # that chat is still working: nothing more is sent to it
        self.assertEqual(out['after']['text'].count('I found 20 gyms in Koramangala.'), 1)
        self.assertEqual(out['after']['text'].count('gyms in Koramangala'), 2)  # what was typed, once, and the reply's own words
        self.assertFalse(out['after']['sendOff'])
        self.assertEqual(out['typed'], ['gyms in Koramangala'])

    def test_a_step_not_yet_drawn_never_lands_on_another_chat(self):
        out = self.run_page(f'''await person.types('gyms in Koramangala'); server.streams[0].push({SEARCHING}, ...{FOUND});
            await Promise.resolve(); await person.newChat(); await ends(0); return {{page: page(), said: said('{A}')}};''')
        self.assertEqual(out['page'], {'text': '', 'sendOff': False})
        self.assertEqual(out['said'], ['I found 20 gyms in Koramangala.'])

    def test_a_position_goes_to_the_chat_that_asked_for_it(self):
        out = self.run_page(f'''await person.types('gyms near me'); await arrives(0, {{type: 'browser'}});
            await person.newChat(); await arrives(0, {{type: 'done', waiting: true}}); await ends(0); await settle(); await settle();
            return {{sent: server.streams.map(s => [s.body.thread_id, !!s.body.location]), page: page()}};''')
        self.assertEqual(out['sent'], [[A, False], [A, True]])
        self.assertEqual(out['page'], {'text': '', 'sendOff': False})

    def test_signing_out_leaves_nothing_of_a_working_chat_for_the_next_account(self):
        out = self.run_page(f'''await person.types('gyms in Koramangala'); await arrives(0, {SEARCHING});
            await person.signsOut(); await person.signsInAs('second');
            await arrives(0, ...{FOUND}); await ends(0);
            return {{others: Object.keys(server.saved.second || {{}}), puts: server.puts.filter(p => p.account === 'second').length, page: page()}};''')
        self.assertEqual((out['others'], out['puts']), ([], 0))
        self.assertEqual(out['page'], {'text': '', 'sendOff': False})

    def test_a_chat_deleted_while_working_does_not_come_back(self):
        out = self.run_page(f'''await person.types('gyms in Koramangala'); await person.newChat(); await person.deletes('{A}');
            await arrives(0, ...{FOUND}); await ends(0); return {{saved: Object.keys(server.saved.first), listed: !!person.row('{A}'), page: page()}};''')
        self.assertEqual(out, {'saved': [], 'listed': False, 'page': {'text': '', 'sendOff': False}})

    def test_a_chat_renamed_while_working_keeps_its_new_name(self):
        out = self.run_page(f'''await person.types('gyms in Koramangala'); await person.newChat(); await person.renames('{A}', 'Morning gym');
            await arrives(0, ...{FOUND}); await ends(0); return {{title: server.saved.first['{A}'].title, said: said('{A}')}};''')
        self.assertEqual(out, {'title': 'Morning gym', 'said': ['I found 20 gyms in Koramangala.']})


if __name__ == '__main__':
    unittest.main()

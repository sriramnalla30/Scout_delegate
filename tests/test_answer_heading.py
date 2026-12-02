"""Offline test of the heading the page puts over the answer in a "search, then answer" turn (static/app.js, run in node): when the
reply is the answer agent's relayed answer, it gets the heading of any follow-up answer, not "The agents' top pick" (which is for the
Coordinator's own count-and-best-place reply after a search). No network.

    python -m unittest discover -s tests -v
"""
import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_page import PANEL, QUIET, Node, constant, function  # noqa: E402

READY = {'type': 'tool_result', 'name': 'scout_agent', 'data': {'status': 'ready', 'business_type': 'gyms', 'args': {'query': 'gyms in Kondapur Hyderabad'}, 'search': {'id': 's1', 'count': 20}}}
ANSWERED = {'type': 'tool_result', 'name': 'answer_agent', 'data': {'status': 'answered', 'answer': 'No parking is listed.', 'searches': [{'id': 's1'}]}}
TOP_PICK, ABOUT = ['⭐', 'The agents’ top pick'], ['💬', 'About your “gyms” search']


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class AnswerHeading(Node):
    def heading_after(self, *events):
        code = QUIET + PANEL + constant('app.js', 'HEAD') + function('app.js', 'replyHead') + function('app.js', 'handle')
        return self.node(code, ''.join(f'await handle({json.dumps(e)});' for e in events) + 'return replyHead();')

    def test_the_coordinators_own_reply_after_a_search_keeps_the_top_pick_heading(self):
        self.assertEqual(self.heading_after(READY), TOP_PICK)

    def test_the_answer_agents_relayed_answer_gets_the_heading_of_a_follow_up_answer(self):
        self.assertEqual(self.heading_after(READY, {'type': 'tool_call', 'name': 'answer_agent', 'args': {}}, ANSWERED), ABOUT)

    def test_a_failed_search_keeps_its_own_heading(self):
        failed = {'type': 'tool_result', 'name': 'scout_agent', 'data': {'status': 'failed', 'problem': 'x'}}
        self.assertEqual(self.heading_after(failed), ['bot-bad', 'Here’s what went wrong'])


if __name__ == '__main__':
    unittest.main()

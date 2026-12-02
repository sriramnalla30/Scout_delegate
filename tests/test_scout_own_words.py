"""Offline tests for what the scout agent is given: the coordinator's request AND the person's own newest message, copied word for word
by the code (the coordinator may drop a brand or a question when it rewrites). The code never reads the message: it only copies it.
No model calls, no network.

    python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langgraph.graph import END, START, MessagesState, StateGraph  # noqa: E402
from langgraph.prebuilt import ToolNode  # noqa: E402

from app import location, scout_agent, tools  # noqa: E402

WORDS = 'find manyavar stores near me show me only those and which three are nearer'
REQUEST = 'manyavar stores near me'


def scout_call(request=REQUEST, call_id='c1'):
    return AIMessage(content='', tool_calls=[{'name': 'scout_agent', 'args': {'request': request}, 'id': call_id, 'type': 'tool_call'}])


class WhatTheScoutIsGiven(unittest.TestCase):

    def run_tool(self, messages, thread=None):
        """Run the real scout_agent tool on a chat that already holds `messages`; returns the text the scout model was given."""
        given = []

        def stream(state, **kwargs):
            given.append(state['messages'][0]['content'])
            return iter([{'messages': [], 'structured_response': scout_agent.Report(status='needs_input', business_type='manyavar stores', missing=['location'])}])

        builder = StateGraph(MessagesState)
        builder.add_node('tools', ToolNode([tools.scout_agent]))
        builder.add_edge(START, 'tools')
        builder.add_edge('tools', END)
        with mock.patch.object(scout_agent, 'get_scout_agent', return_value=mock.Mock(stream=stream)):
            builder.compile().invoke({'messages': messages}, {'configurable': {'thread_id': thread}} if thread else None)
        self.assertEqual(len(given), 1)
        return given[0]

    def test_the_scout_gets_the_request_and_the_persons_own_words(self):
        self.assertEqual(self.run_tool([HumanMessage(content=WORDS), scout_call()]), f"Request: {REQUEST}\nThe person's own words: {WORDS}")

    def test_the_newest_message_of_the_person_is_the_one_copied(self):
        chat = [HumanMessage(content='gyms in Kondapur Hyderabad'), scout_call('gyms in Kondapur Hyderabad', 'c0'),
                ToolMessage(content='{}', name='scout_agent', tool_call_id='c0'), AIMessage(content='Found 20 gyms.'),
                HumanMessage(content='any cafes there?'), scout_call('cafes in Kondapur Hyderabad')]
        self.assertEqual(self.run_tool(chat), "Request: cafes in Kondapur Hyderabad\nThe person's own words: any cafes there?")

    def test_an_answer_to_a_question_is_not_a_message_so_the_first_words_stay(self):
        chat = [HumanMessage(content='gyms near me'), AIMessage(content='', tool_calls=[{'name': 'ask_user', 'args': {'question': 'Which area?'}, 'id': 'q1', 'type': 'tool_call'}]),
                ToolMessage(content='Kondapur Hyderabad', name='ask_user', tool_call_id='q1'), scout_call('gyms near me. Answer: Kondapur Hyderabad')]
        self.assertEqual(self.run_tool(chat), "Request: gyms near me. Answer: Kondapur Hyderabad\nThe person's own words: gyms near me")

    def test_a_message_written_in_blocks_is_copied_as_text(self):
        message = HumanMessage(content=[{'type': 'text', 'text': 'जिम '}, {'type': 'text', 'text': 'कोंडापुर'}])
        self.assertEqual(self.run_tool([message, scout_call('जिम कोंडापुर')]), "Request: जिम कोंडापुर\nThe person's own words: जिम कोंडापुर")

    def test_a_chat_with_no_message_of_the_person_gives_the_request_alone(self):
        self.assertEqual(self.run_tool([scout_call()]), f'Request: {REQUEST}')

    def test_the_position_line_follows_and_the_numbers_never_do(self):
        thread = 'own-words-thread'
        location.hold(thread, {'lat': 17.44, 'lng': 78.349, 'accuracy_m': 20})
        self.addCleanup(location.forget, thread)
        given = self.run_tool([HumanMessage(content=WORDS), scout_call()], thread)
        self.assertEqual(given, f"Request: {REQUEST}\nThe person's own words: {WORDS}\n\n{scout_agent.position_line(location.HELD)}")
        self.assertNotIn('17.44', given)
        self.assertNotIn('78.349', given)


if __name__ == '__main__':
    unittest.main()

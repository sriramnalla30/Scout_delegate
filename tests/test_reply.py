"""Offline tests of how the page shows an agent's reply (static/reply.js, run in node): the plain text of a reply may still carry
a little markdown (a dash before each line of a list, **bold**, a `#` before a heading or a place number), and the page must show
real lists and bold words, never the marks themselves. The marks are formatting, not meaning: nothing here decides what a
reply says. The drawing is checked with a tiny stand-in for the page. No network.

    python -m unittest discover -s tests -v
"""
import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_page import Node, source  # noqa: E402

LOAD = 'const window = {}; const document = {};' + source('reply.js') + ';'


def text(*parts):
    return [{'text': p} if isinstance(p, str) else p for p in parts]


def bold(s):
    return {'text': s, 'bold': True}


def rank(s):
    return {'text': s, 'rank': True}


def para(*lines):
    return {'kind': 'p', 'lines': [text(*line) if isinstance(line, tuple) else text(line) for line in lines]}


def items(kind, *each):
    return {'kind': kind, 'items': [text(*i) if isinstance(i, tuple) else text(i) for i in each]}


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Blocks(Node):
    def blocks(self, reply):
        return self.node(LOAD, f'return window.Reply.blocks({json.dumps(reply)});')

    def test_plain_words_stay_as_they_are(self):
        self.assertEqual(self.blocks('Gold Gym opens at 6 am.'), [para('Gold Gym opens at 6 am.')])

    def test_a_blank_line_starts_a_new_paragraph_and_a_new_line_stays_in_the_same_one(self):
        self.assertEqual(self.blocks('One.\nTwo.\n\nThree.'), [para('One.', 'Two.'), para('Three.')])

    def test_a_dash_before_each_line_makes_a_list_without_the_dash(self):
        self.assertEqual(self.blocks('Two places:\n- Gold Gym\n- DC Gym'), [para('Two places:'), items('ul', 'Gold Gym', 'DC Gym')])

    def test_other_bullets_make_the_same_list(self):
        for mark in ('*', '•', '–', '—'):
            with self.subTest(mark=mark):
                self.assertEqual(self.blocks(f'{mark} Gold Gym\n{mark} DC Gym'), [items('ul', 'Gold Gym', 'DC Gym')])

    def test_numbers_make_a_numbered_list(self):
        self.assertEqual(self.blocks('1. Gold Gym\n2) DC Gym'), [items('ol', 'Gold Gym', 'DC Gym')])

    def test_a_dash_inside_a_word_or_a_number_is_not_a_bullet(self):
        for line in ('Pan-Asian food', '-5 degrees', 'Gold Gym - open now', '2024 was a good year'):
            with self.subTest(line=line):
                self.assertEqual(self.blocks(line), [para(line)])

    def test_bold_words_are_bold_without_the_stars(self):
        self.assertEqual(self.blocks('These are the **only** gyms.'), [para(('These are the ', bold('only'), ' gyms.'))])
        self.assertEqual(self.blocks('__Open__ now'), [para((bold('Open'), ' now'))])

    def test_italic_words_are_italic_without_the_stars_but_a_sum_is_left_alone(self):
        self.assertEqual(self.blocks('It is *very* close.'), [para(('It is ', {'text': 'very', 'italic': True}, ' close.'))])
        self.assertEqual(self.blocks('5 * 3 = 15'), [para('5 * 3 = 15')])

    def test_a_star_mark_that_never_closes_is_dropped(self):
        self.assertEqual(self.blocks('The **only'), [para('The only')])

    def test_backticks_are_dropped(self):
        self.assertEqual(self.blocks('Use `Gold Gym` here'), [para('Use Gold Gym here')])

    def test_a_heading_is_one_bold_line_without_the_hashes(self):
        self.assertEqual(self.blocks('## Best picks\nGold Gym'), [para((bold('Best picks'),), 'Gold Gym')])

    def test_a_place_number_is_shown_as_a_number_and_a_hash_with_a_digit_is_not_a_heading(self):
        self.assertEqual(self.blocks('- #16 Gold Gym\n- #20 DC Gym'), [items('ul', (rank('16'), 'Gold Gym'), (rank('20'), 'DC Gym'))])
        self.assertEqual(self.blocks('#16 is the best'), [para((rank('16'), 'is the best'))])

    def test_a_table_becomes_plain_lines(self):
        self.assertEqual(self.blocks('| Name | Rating |\n|---|---|\n| Gold Gym | 4.6 |'), [para('Name · Rating', 'Gold Gym · 4.6')])

    def test_a_rule_line_and_a_quote_mark_are_dropped(self):
        self.assertEqual(self.blocks('Hello\n---\n> quoted'), [para('Hello', 'quoted')])

    def test_the_reply_of_the_screenshot(self):
        reply = ('The saved results do include places that offer Zumba together with a gym:\n\n'
                 '- #16 Gold’s Gym Vijayawada (Labbipet) – “Gym … Zumba” – phone 09515101377  \n'
                 '- #20 DC GYM – “ZUMBA & CROSS FIT” – no phone listed  \n\n'
                 'These are the **only** listed gyms that mention Zumba.')
        self.assertEqual(self.blocks(reply), [
            para('The saved results do include places that offer Zumba together with a gym:'),
            items('ul', (rank('16'), 'Gold’s Gym Vijayawada (Labbipet) – “Gym … Zumba” – phone 09515101377'),
                  (rank('20'), 'DC GYM – “ZUMBA & CROSS FIT” – no phone listed')),
            para(('These are the ', bold('only'), ' listed gyms that mention Zumba.'))])

    def test_nothing_gives_nothing(self):
        self.assertEqual(self.blocks(''), [])
        self.assertEqual(self.blocks('  \n\n '), [])


# a tiny stand-in for the page: elements that remember their tag, class, children and text
FAKE = '''
const made = [];
class Node_ { constructor(tag) { this.tag = tag; this.kids = []; this.className = ''; this.hidden = false; }
  append(...k) { this.kids.push(...k); } replaceChildren(...k) { this.kids = k; } set textContent(v) { this.kids = [v]; } }
document.createElement = tag => new Node_(tag);
document.createTextNode = s => String(s);
const shape = n => typeof n === 'string' ? n : [n.tag + (n.className ? '.' + n.className : ''), ...n.kids.map(shape)];
'''


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Drawing(Node):
    def drawn(self, reply):
        return self.node('const window = {}; const document = {};' + FAKE + source('reply.js') + ';',
                         f'const box = document.createElement("div"); window.Reply.render(box, {json.dumps(reply)}); return box.kids.map(shape);')

    def test_a_list_is_drawn_as_a_list_with_a_number_badge(self):
        self.assertEqual(self.drawn('Two:\n- #16 Gold Gym\n- DC Gym'), [
            ['p', 'Two:'],
            ['ul', ['li.ranked', ['span.rk', '16'], 'Gold Gym'], ['li', 'DC Gym']]])

    def test_bold_is_drawn_as_strong_and_lines_of_one_paragraph_are_separated_by_a_break(self):
        self.assertEqual(self.drawn('A **b** c\nd'), [['p', 'A ', ['strong', 'b'], ' c', ['br'], 'd']])

    def test_markup_in_a_reply_stays_text(self):
        # nothing the model wrote is ever read as page code: only text nodes carry its words
        self.assertEqual(self.drawn('<img src=x onerror=alert(1)> **<b>hi</b>**'), [['p', '<img src=x onerror=alert(1)> ', ['strong', '<b>hi</b>']]])

    def test_an_empty_reply_draws_nothing(self):
        self.assertEqual(self.drawn(''), [])


if __name__ == '__main__':
    unittest.main()

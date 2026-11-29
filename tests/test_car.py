"""Offline checks for the typing car (static/car.js): its two sums, run for real in node.

  .venv\\Scripts\\python.exe -m unittest discover -s tests -p test_car.py -v
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAR = ROOT / 'static' / 'car.js'


def run(name, calls):
    """Call the function `name` of static/car.js once per argument list; the answers come back in the same order."""
    found = re.search(rf'^function {name}\(.*?^}}', CAR.read_text('utf-8'), re.M | re.S)
    if not found:
        raise AssertionError(f'static/car.js has no function {name}')
    script = f'{found.group(0)}; process.stdout.write(JSON.stringify({json.dumps(calls)}.map(a => {name}(...a))));'
    done = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
    return json.loads(done.stdout)


def steady(start, gap, count, chars=1):
    """`count` strokes, `gap` milliseconds apart, as the page records them: [time, characters added]."""
    return [[start + i * gap, chars] for i in range(count)]


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Speed(unittest.TestCase):
    """typingSpeed(strokes, now): words per minute (5 characters = 1 word) over the last 5 seconds, or null."""

    def speed(self, strokes, now):
        return run('typingSpeed', [[strokes, now]])[0]

    def test_nothing_typed(self):
        self.assertIsNone(self.speed([], 5000))

    def test_it_needs_five_characters(self):
        self.assertIsNone(self.speed(steady(0, 500, 4), 2000))
        self.assertIsNotNone(self.speed(steady(0, 500, 5), 2000))

    def test_it_needs_one_second(self):
        strokes = steady(0, 100, 8)
        self.assertIsNone(self.speed(strokes, 999))
        self.assertIsNotNone(self.speed(strokes, 1000))

    def test_steady_typing(self):
        self.assertEqual(self.speed(steady(0, 200, 16), 3000), 60)  # 5 characters a second
        self.assertEqual(self.speed(steady(0, 100, 31), 3000), 120)

    def test_only_the_last_five_seconds_count(self):
        slow, fast = steady(0, 1000, 15), steady(14100, 100, 50)  # 15 slow seconds, then 5 fast ones
        self.assertEqual(self.speed(slow + fast, 19000), 120)

    def test_the_number_falls_while_the_person_hesitates(self):
        strokes = steady(0, 200, 16)
        self.assertLess(self.speed(strokes, 4400), self.speed(strokes, 3000))

    def test_a_short_pause_stays_in_the_same_run(self):
        strokes = steady(0, 200, 11) + steady(4000, 200, 6)  # 2 seconds of thinking in the middle
        self.assertEqual(self.speed(strokes, 5000), 38)  # 16 characters in 5 seconds

    def test_a_long_pause_starts_afresh(self):
        before = steady(0, 100, 30)
        self.assertIsNone(self.speed(before + steady(20000, 300, 4), 21200))  # only 4 characters since the pause
        self.assertEqual(self.speed(before + steady(20000, 200, 11), 22000), 60)  # the old burst does not count

    def test_nothing_is_shown_long_after_the_last_key(self):
        self.assertIsNone(self.speed(steady(0, 200, 16), 7000))

    def test_words_that_arrive_whole_are_counted_by_their_characters(self):
        self.assertEqual(self.speed([[0, 5], [1000, 6], [2000, 5]], 2000), 66)  # the first word only starts the clock

    def test_one_single_arrival_is_not_a_speed(self):
        self.assertIsNone(self.speed([[0, 12]], 1500))

    def test_deleting_adds_nothing_and_does_not_start_the_clock(self):
        deleting_first = [[0, 0], [500, 0]] + steady(2000, 200, 11)
        self.assertEqual(self.speed(deleting_first, 4000), 60)
        deleting_between = steady(0, 200, 11) + [[2100, 0], [2150, 0]] + steady(2200, 200, 5)
        self.assertEqual(self.speed(sorted(deleting_between), 3000), 60)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class WhatCounts(unittest.TestCase):
    """typedCount(inputType, data, lengthBefore, lengthAfter): characters typed, 0 for erasing, null for anything else."""

    def check(self, cases):
        got = run('typedCount', [list(args) for args, _ in cases])
        for (args, want), have in zip(cases, got):
            with self.subTest(args=args):
                self.assertEqual(have, want)

    def test_keys(self):
        self.check([(('insertText', 'a', 3, 4), 1),
                    (('insertText', 'a', 20, 5), 1),  # typed over a selection: the box got shorter
                    (('insertText', '\U0001F600', 0, 2), 1),  # one emoji, two code units
                    (('insertLineBreak', None, 3, 4), 1),
                    (('insertParagraph', None, 3, 4), 1)])

    def test_phone_keyboards_that_compose(self):
        self.check([(('insertCompositionText', 'h', 0, 1), 1),
                    (('insertCompositionText', 'hell', 3, 4), 1),  # the whole word comes each time: only what was added counts
                    (('insertCompositionText', 'hello', 5, 5), 0),
                    (('insertCompositionText', 'hel', 4, 3), 0),
                    (('insertCompositionText', 'morning', 0, 7), 7),
                    (('insertText', None, 3, 9), 6)])  # no data given: the box tells

    def test_erasing(self):
        self.check([(('deleteContentBackward', None, 4, 3), 0),
                    (('deleteContentForward', None, 4, 3), 0),
                    (('deleteWordBackward', None, 9, 4), 0)])

    def test_text_that_was_not_typed(self):
        kinds = ['insertFromPaste', 'insertFromPasteAsQuotation', 'insertFromDrop', 'insertReplacementText', 'insertFromYank',
                 'insertTranspose', 'historyUndo', 'historyRedo', 'deleteByCut', 'deleteByDrag', '', None]
        self.check([((kind, 'some words', 0, 10), None) for kind in kinds])

    def test_a_long_piece_at_once_is_not_typing(self):  # dictation, or a keyboard's own clipboard button
        sentence = 'find me a quiet cafe with good wifi near the park'
        self.check([(('insertText', sentence, 0, len(sentence)), None),
                    (('insertCompositionText', sentence, 0, len(sentence)), None)])


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Script(unittest.TestCase):
    def test_car_js_parses(self):
        done = subprocess.run(['node', '--check', str(CAR)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == '__main__':
    unittest.main()

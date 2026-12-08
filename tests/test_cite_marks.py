"""Citation marks written in other styles become [n], so the chat links them to passages."""

import unittest

from backend.cite_marks import normalise


class CiteMarkTests(unittest.TestCase):
    def test_lenticular_and_fullwidth_brackets(self):
        self.assertEqual(normalise("“implemented, measured, and scaled”【2】. He"), "“implemented, measured, and scaled”[2]. He")
        self.assertEqual(normalise("see ［4］ and 〔1〕"), "see [4] and [1]")

    def test_source_labels_and_daggers(self):
        self.assertEqual(normalise("x【3†source】y [2†L10-L20]"), "x[3]y [2]")
        self.assertEqual(normalise("[Passage 2] [Sources 1, 3]"), "[2] [1, 3]")

    def test_lists_and_ranges(self):
        self.assertEqual(normalise("【1, 2】 [2-4] [1 and 5]"), "[1, 2] [2, 3, 4] [1, 5]")

    def test_other_brackets_are_left_alone(self):
        for text in ("[1][2]", "array[i]", "[note]", "plain text"):
            self.assertEqual(normalise(text), text)


if __name__ == "__main__":
    unittest.main()

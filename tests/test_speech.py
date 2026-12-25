"""Word timings good enough to cut on. Numbers come from a real recording."""

from __future__ import annotations

import unittest

from fcp_cli.core.speech import sentences, words_from_tokens


def tok(text: str, begin: float, end: float, point: float) -> dict:
    return {"text": text, "offsets": {"from": int(begin * 1000), "to": int(end * 1000)}, "t_dtw": int(round(point * 100))}


TOKENS = [
    tok("[_BEG_]", 0, 0, -0.01), tok(" At", 2.48, 2.65, 2.56), tok(" dawn", 2.65, 2.99, 2.98), tok(",", 2.99, 3.16, 3.0),
    tok(" we", 3.16, 3.35, 3.62), tok(" can", 3.52, 3.68, 3.80), tok(" go", 3.68, 3.85, 3.98), tok(" home", 3.85, 4.2, 4.38), tok(".", 4.2, 4.37, 4.4),
]
SILENCES = [(2.277, 2.398), (3.393, 3.514), (4.519, 4.643)]


class WordTimes(unittest.TestCase):
    def setUp(self) -> None:
        self.words = {w["word"]: w for w in words_from_tokens(TOKENS, SILENCES)}

    def test_punctuation_joins_its_word(self) -> None:
        self.assertEqual(list(self.words), ["At", "dawn,", "we", "can", "go", "home."])

    def test_a_pause_sets_both_edges(self) -> None:
        self.assertEqual(self.words["dawn,"]["end"], 3.393)
        self.assertEqual(self.words["we"]["start"], 3.514)

    def test_first_and_last_words_reach_the_surrounding_silence(self) -> None:
        self.assertEqual(self.words["At"]["start"], 2.398)
        self.assertEqual(self.words["home."]["end"], 4.519)

    def test_words_without_a_pause_touch_and_never_overlap(self) -> None:
        self.assertEqual(self.words["we"]["end"], self.words["can"]["start"])
        self.assertTrue(3.514 < self.words["can"]["start"] < 3.80)

    def test_without_alignment_points_the_plain_times_are_used(self) -> None:
        plain = [{**t, "t_dtw": -1} for t in TOKENS]
        self.assertAlmostEqual(words_from_tokens(plain, [])[0]["start"], 2.48)

    def test_sentences_for_reading(self) -> None:
        self.assertEqual(sentences(list(self.words.values())), [{"at": 2.4, "text": "At dawn, we can go home."}])


if __name__ == "__main__":
    unittest.main()

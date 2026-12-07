"""A stopped question gives up at once, even while a model or query is still running."""

import threading
import time
import unittest

from backend import stopping


class StoppingTests(unittest.TestCase):
    def test_a_slow_call_is_abandoned_when_stopped(self):
        threading.Timer(0.3, lambda: stopping.stop("q1")).start()
        started = time.monotonic()
        with stopping.watch("q1"):
            with self.assertRaises(stopping.Stopped):
                stopping.run(time.sleep, 5)
        self.assertLess(time.monotonic() - started, 2)

    def test_a_stop_that_arrives_first_still_counts(self):
        self.assertEqual(stopping.stop("q2"), {"stopped": False})
        with stopping.watch("q2"):
            with self.assertRaises(stopping.Stopped):
                stopping.check()

    def test_without_an_id_nothing_changes(self):
        with stopping.watch(""):
            self.assertEqual(stopping.run(lambda: 42), 42)
            stopping.check()

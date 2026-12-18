"""Which keyword failures are logged, and so reach a daemon's ``lasterror``."""
from __future__ import annotations

import logging
import unittest

from libby.keyword import FloatKeyword, TriggerKeyword


def _fail(error: Exception):
    """Return a handler that raises error."""
    def handler(*_args):
        raise error
    return handler


class KeywordFailureLoggingTests(unittest.TestCase):
    """A handler's failure is logged; a rejected value is the caller's error."""

    def setUp(self) -> None:
        self.logger = logging.getLogger(f"keywordtest-{self.id()}")

    def _keyword(self, **handlers) -> FloatKeyword:
        keyword = FloatKeyword("position", **handlers)
        keyword.logger = self.logger
        return keyword

    def test_logs_a_failing_getter(self):
        """Log a getter that cannot reach its hardware."""
        keyword = self._keyword(getter=_fail(RuntimeError("controller unreachable")))
        with self.assertLogs(self.logger, logging.ERROR) as logs:
            reply = keyword.handle({})
        self.assertEqual(reply, {"ok": False, "error": "controller unreachable"})
        self.assertEqual(logs.records[0].getMessage(), "position: controller unreachable")

    def test_logs_a_failing_setter(self):
        """Log a setter that fails for a reason other than the value."""
        keyword = self._keyword(setter=_fail(OSError("serial port closed")))
        with self.assertLogs(self.logger, logging.ERROR) as logs:
            self.assertFalse(keyword.handle({"value": 1.0})["ok"])
        self.assertEqual(logs.records[0].getMessage(), "position: serial port closed")

    def test_logs_a_failing_action(self):
        """Log a trigger whose action fails."""
        keyword = TriggerKeyword("home", action=_fail(RuntimeError("limit switch stuck")))
        keyword.logger = self.logger
        with self.assertLogs(self.logger, logging.ERROR) as logs:
            self.assertFalse(keyword.handle({"value": True})["ok"])
        self.assertEqual(logs.records[0].getMessage(), "home: limit switch stuck")

    def test_leaves_a_rejected_value_unlogged(self):
        """Leave a wrong type, a validator message and a setter's ValueError to the caller."""
        keyword = self._keyword(getter=lambda: 0.0, setter=_fail(ValueError("out of range")),
                                validator=lambda v: "too far" if v > 100 else None)
        with self.assertNoLogs(self.logger):
            self.assertEqual(keyword.handle({"value": "abc"})["ok"], False)
            self.assertEqual(keyword.handle({"value": 200.0})["error"], "too far")
            self.assertEqual(keyword.handle({"value": 50.0})["error"], "out of range")

    def test_logs_nothing_without_a_logger(self):
        """Reply with the failure alone when no logger is set."""
        keyword = FloatKeyword("position", getter=_fail(RuntimeError("unreachable")))
        self.assertEqual(keyword.handle({}), {"ok": False, "error": "unreachable"})


if __name__ == "__main__":
    unittest.main()

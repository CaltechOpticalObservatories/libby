"""Unit tests for StringKeyword choices. No transport needed."""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout

from libby import KeywordRegistry, StringKeyword
from libby.cli.libby_cli import _emit_describe

CHOICES = ("in", "out")


def _rw(**kwargs) -> StringKeyword:
    """Build a read-write string keyword backed by a one-slot store."""
    store = {"value": "out"}
    keyword = StringKeyword(
        "positionnamed",
        getter=lambda: store["value"],
        setter=lambda v: store.update(value=v),
        **kwargs,
    )
    keyword.store = store  # type: ignore[attr-defined]
    return keyword


class ChoicesTests(unittest.TestCase):
    """What choices accept, reject and advertise."""

    def test_listed_value_is_applied(self):
        keyword = _rw(choices=CHOICES)
        self.assertEqual(keyword.handle({"value": "in"}), {"ok": True, "value": "in"})
        self.assertEqual(keyword.store["value"], "in")

    def test_unlisted_value_is_rejected_before_setter(self):
        keyword = _rw(choices=CHOICES)
        resp = keyword.handle({"value": "middle"})
        self.assertFalse(resp["ok"])
        self.assertIn("'in', 'out'", resp["error"])
        self.assertEqual(keyword.store["value"], "out")

    def test_without_choices_any_string_is_accepted(self):
        keyword = _rw()
        self.assertTrue(keyword.handle({"value": "anything"})["ok"])
        self.assertNotIn("choices", keyword.describe())

    def test_describe_lists_choices(self):
        self.assertEqual(_rw(choices=CHOICES).describe()["choices"], ["in", "out"])

    def test_empty_or_non_string_choices_fail_at_construction(self):
        for bad in ((), ("in", 3)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _rw(choices=bad)

    def test_registry_passes_choices(self):
        registry = KeywordRegistry()
        keyword = registry.string("mode", getter=lambda: "in", choices=CHOICES)
        self.assertEqual(keyword.choices, CHOICES)

    def test_cli_describe_prints_choices(self):
        out = io.StringIO()
        with redirect_stdout(out):
            _emit_describe("hsfei.lsm.positionnamed",
                           _rw(choices=CHOICES).describe(), as_json=False)
        self.assertIn("choices", out.getvalue())
        self.assertIn("in, out", out.getvalue())


if __name__ == "__main__":
    unittest.main()

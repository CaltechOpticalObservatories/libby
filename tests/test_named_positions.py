"""Unit tests for NamedPositions with fake axes. No transport needed."""
from __future__ import annotations

import unittest
from typing import Any, Optional

from libby import KeywordRegistry
from libby.named_positions import CUSTOM, Axis, NamedPositions, Stage, register_named_positions

POSITIONS = {
    "yj_onaxis": {"h": 2.643, "v": 22.603},
    "hk_onaxis": {"h": 2.490, "v": 2.630},
    "h_home": {"h": 0.0},
}


class FakeAxis:
    """In-memory axis that records moves and halts."""

    def __init__(self, name: str, position: Any = 0.0, *, error: Optional[str] = None,
                 reject: bool = False) -> None:
        self.name = name
        self.value = position
        self.error = error
        self.reject = reject
        self.is_moving = False
        self.moves: list[Any] = []
        self.halted = False

    def move(self, target: Any) -> None:
        if self.reject:
            raise RuntimeError("controller rejected move")
        self.moves.append(target)
        self.value = target

    def halt(self) -> None:
        self.halted = True

    def axis(self, tolerance: float = 0.005) -> Axis:
        return Axis(self.name, position=lambda: self.value, move=self.move,
                    check=lambda _t: self.error, halt=self.halt,
                    moving=lambda: self.is_moving, tolerance=tolerance)


def _build(*fakes: FakeAxis, positions=POSITIONS, tolerance: float = 0.005) -> NamedPositions:
    return NamedPositions("positionnamed", positions, [f.axis(tolerance) for f in fakes])


class GotoTests(unittest.TestCase):
    """What a write moves, refuses and cleans up."""

    def test_moves_every_listed_axis(self):
        h, v = FakeAxis("h"), FakeAxis("v")
        _build(h, v).goto("hk_onaxis")
        self.assertEqual((h.moves, v.moves), ([2.490], [2.630]))

    def test_subset_moves_only_listed_axes(self):
        h, v = FakeAxis("h", 5.0), FakeAxis("v")
        _build(h, v).goto("h_home")
        self.assertEqual((h.moves, v.moves), ([0.0], []))

    def test_failed_check_moves_nothing(self):
        h, v = FakeAxis("h"), FakeAxis("v", error="beyond softmax")
        with self.assertRaisesRegex(ValueError, "v: beyond softmax"):
            _build(h, v).goto("yj_onaxis")
        self.assertEqual((h.moves, v.moves), ([], []))

    def test_rejected_command_halts_started_axes(self):
        h, v = FakeAxis("h"), FakeAxis("v", reject=True)
        with self.assertRaises(RuntimeError):
            _build(h, v).goto("yj_onaxis")
        self.assertTrue(h.halted)
        self.assertTrue(v.halted)


class CurrentTests(unittest.TestCase):
    """What a read reports."""

    def test_within_tolerance_reads_name(self):
        self.assertEqual(_build(FakeAxis("h", 2.492), FakeAxis("v", 2.628)).current(), "hk_onaxis")

    def test_outside_tolerance_reads_custom(self):
        self.assertEqual(_build(FakeAxis("h", 2.5), FakeAxis("v", 2.63)).current(), CUSTOM)

    def test_moving_axis_reads_custom(self):
        h, v = FakeAxis("h", 2.49), FakeAxis("v", 2.63)
        v.is_moving = True
        self.assertEqual(_build(h, v).current(), CUSTOM)

    def test_per_axis_tolerance(self):
        h, v = FakeAxis("h", 2.5), FakeAxis("v", 2.63)
        named = NamedPositions("positionnamed", POSITIONS, [h.axis(0.02), v.axis(0.0)])
        self.assertEqual(named.current(), "hk_onaxis")

    def test_first_match_in_config_order_wins(self):
        positions = {"h_only": {"h": 1.0}, "both": {"h": 1.0, "v": 2.0}}
        named = _build(FakeAxis("h", 1.0), FakeAxis("v", 2.0), positions=positions)
        self.assertEqual(named.current(), "h_only")

    def test_discrete_targets_match_exactly(self):
        wheel = FakeAxis("wheel", 3)
        named = _build(wheel, positions={"empty": 1, "halpha": 3}, tolerance=0.0)
        self.assertEqual(named.current(), "halpha")
        named.goto("empty")
        self.assertEqual(named.current(), "empty")


class ConfigTests(unittest.TestCase):
    """What a configuration is refused at construction."""

    def test_unknown_axis_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown axes"):
            _build(FakeAxis("h"), positions={"x": {"focus": 1.0}})

    def test_bare_target_needs_a_single_axis(self):
        with self.assertRaises(ValueError):
            _build(FakeAxis("h"), FakeAxis("v"), positions={"x": 1.0})

    def test_empty_positions_are_rejected(self):
        for positions in ({}, {"x": {}}):
            with self.subTest(positions=positions), self.assertRaises(ValueError):
                _build(FakeAxis("h"), positions=positions)


class RegisterTests(unittest.TestCase):
    """The keyword a NamedPositions registers."""

    def test_keyword_round_trip(self):
        h, v = FakeAxis("h"), FakeAxis("v")
        keyword = _build(h, v).register(KeywordRegistry())
        self.assertEqual(keyword.describe()["choices"], list(POSITIONS))
        self.assertEqual(keyword.handle({"value": "yj_onaxis"}), {"ok": True, "value": "yj_onaxis"})
        self.assertEqual(keyword.handle({}), {"ok": True, "value": "yj_onaxis"})
        self.assertFalse(keyword.handle({"value": "nowhere"})["ok"])


def _stage(fake: FakeAxis, suffix: str = "", **spec) -> Stage:
    return Stage(spec, suffix, fake.axis(tolerance=0.0))


class RegisterFromConfigTests(unittest.TestCase):
    """Keywords built from top-level and per-stage config."""

    def test_top_level_registers_one_keyword_with_stage_tolerance(self):
        h, v = FakeAxis("h", 2.5), FakeAxis("v", 2.63)
        registry = KeywordRegistry()
        groups = register_named_positions(
            registry, POSITIONS,
            [_stage(h, position_tolerance=0.02), _stage(v, position_tolerance=0.0)])
        self.assertEqual([k.name for k in registry.drain()], ["positionnamed"])
        self.assertEqual(groups[0].current(), "hk_onaxis")

    def test_per_stage_registers_suffixed_keywords(self):
        red, blue = FakeAxis("red", 1.0), FakeAxis("blue")
        registry = KeywordRegistry()
        register_named_positions(registry, None, [
            _stage(red, "r", named_positions={"in": 1.0}, position_tolerance=0.01),
            _stage(blue, "b", named_positions={"in": 2.0}, position_tolerance=0.01),
        ])
        keywords = {k.name: k for k in registry.drain()}
        self.assertEqual(set(keywords), {"positionnamedr", "positionnamedb"})
        self.assertEqual(keywords["positionnamedr"].handle({})["value"], "in")

    def test_stage_without_names_needs_no_tolerance(self):
        h, v = FakeAxis("h"), FakeAxis("v")
        register_named_positions(KeywordRegistry(), {"home": {"h": 0.0}},
                                 [_stage(h, position_tolerance=0.01), _stage(v)])

    def test_missing_tolerance_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "position_tolerance"):
            register_named_positions(KeywordRegistry(), {"home": {"h": 0.0}},
                                     [_stage(FakeAxis("h"))])

    def test_both_placements_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "not both"):
            register_named_positions(KeywordRegistry(), {"home": {"h": 0.0}}, [
                _stage(FakeAxis("h"), named_positions={"in": 1.0}, position_tolerance=0.01)])

    def test_nothing_configured_registers_nothing(self):
        registry = KeywordRegistry()
        self.assertEqual(register_named_positions(registry, None, [_stage(FakeAxis("h"))]), [])
        self.assertEqual(registry.drain(), [])

    def test_integer_yaml_keys_are_stage_names(self):
        one = FakeAxis("1", 0.0)
        groups = register_named_positions(KeywordRegistry(), {"zero": {1: 0.0}},
                                          [_stage(one, position_tolerance=0.01)])
        self.assertEqual(groups[0].current(), "zero")


if __name__ == "__main__":
    unittest.main()

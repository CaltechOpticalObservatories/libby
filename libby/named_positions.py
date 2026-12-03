"""Named positions: one string keyword that moves a set of axes to configured targets."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from numbers import Real
from typing import Any

from .keyword import StringKeyword
from .keyword_registry import KeywordRegistry

CUSTOM = "custom"
"""Value read back when the axes are not at any named position."""


def _no_check(_target: Any) -> str | None:
    return None


@dataclass(frozen=True)
class Axis:
    """One axis as seen by :class:`NamedPositions`.

    ``move`` returns once the command is accepted. ``check`` returns an error
    message for a target the axis must not be sent to (limits, unreferenced).
    ``tolerance`` 0 means an exact match, which suits discrete targets.
    """

    name: str
    position: Callable[[], Any]
    move: Callable[[Any], None]
    check: Callable[[Any], str | None] = _no_check
    halt: Callable[[], None] | None = None
    moving: Callable[[], bool] | None = None
    tolerance: float = 0.0

    def at(self, target: Any) -> bool:
        """Return whether the axis is settled within tolerance of ``target``."""
        if self.moving is not None and self.moving():
            return False
        current = self.position()
        if isinstance(current, Real) and isinstance(target, Real):
            return abs(float(current) - float(target)) <= self.tolerance
        return bool(current == target)


class NamedPositions:
    """Map names to per-axis targets and expose them as one string keyword.

    ``positions`` maps each name to ``{axis_name: target}``, listing any subset
    of ``axes``. With a single axis a name may map to a bare target. Reading
    returns the first name, in config order, whose listed axes are all at
    their targets, else :data:`CUSTOM`.
    """

    def __init__(self, keyword: str, positions: Mapping[str, Any], axes: Sequence[Axis]) -> None:
        if not positions:
            raise ValueError(f"{keyword}: no named positions")
        self.keyword = keyword
        self._axes = {axis.name: axis for axis in axes}
        self._targets = {name: self._normalize(name, spec) for name, spec in positions.items()}

    def _normalize(self, name: str, spec: Any) -> dict[str, Any]:
        if not isinstance(spec, Mapping):
            if len(self._axes) != 1:
                raise ValueError(f"{self.keyword}: '{name}' must map axis names to targets")
            return {next(iter(self._axes)): spec}
        if not spec:
            raise ValueError(f"{self.keyword}: '{name}' lists no axes")
        unknown = [axis for axis in spec if axis not in self._axes]
        if unknown:
            raise ValueError(f"{self.keyword}: '{name}' names unknown axes {unknown}")
        return dict(spec)

    @property
    def names(self) -> tuple[str, ...]:
        """Return the configured names in config order."""
        return tuple(self._targets)

    def current(self) -> str:
        """Return the name of the position the axes are at, else :data:`CUSTOM`."""
        for name, targets in self._targets.items():
            if all(self._axes[axis].at(target) for axis, target in targets.items()):
                return name
        return CUSTOM

    def goto(self, name: str) -> None:
        """Check every listed axis, then command them; halt started axes if one is rejected."""
        targets = self._targets[name]
        errors = [f"{axis}: {err}" for axis, target in targets.items()
                  if (err := self._axes[axis].check(target))]
        if errors:
            raise ValueError(f"cannot move to '{name}': {'; '.join(errors)}")
        started: list[Axis] = []
        try:
            for axis_name, target in targets.items():
                axis = self._axes[axis_name]
                started.append(axis)
                axis.move(target)
        except Exception:
            for axis in started:
                if axis.halt is not None:
                    axis.halt()
            raise

    def register(self, registry: KeywordRegistry, *, description: str = "",
                 timeout_s: float | None = None) -> StringKeyword:
        """Register the read-write keyword with :attr:`names` as its choices."""
        return registry.string(
            self.keyword, getter=self.current, setter=self.goto, choices=self.names,
            description=description, timeout_s=timeout_s,
        )


__all__ = ["Axis", "CUSTOM", "NamedPositions"]

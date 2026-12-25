"""P420: platform-independent window placement in Qt logical coordinates."""
from __future__ import annotations

from typing import Sequence

Rect = tuple[int, int, int, int]


def valid_bounds(value: object) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == 4
            and all(type(v) is int and abs(v) <= 100_000 for v in value)
            and value[2] >= 320 and value[3] >= 240)


def _intersection(a: Rect, b: Rect) -> int:
    return max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(
        0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


def fit_window_bounds(screens: Sequence[Rect], saved: object = None,
                      preferred: tuple[int, int] = (1140, 740)) -> Rect:
    """Use available screen geometry, not physical pixels or a guessed DPI ratio.

    Primary screen is first. A detached monitor or stale geometry is recovered
    by centering the window on the primary display and fitting its work area.
    """
    usable = [rect for rect in screens if rect[2] > 0 and rect[3] > 0]
    if not usable:
        usable = [(0, 0, 1280, 720)]
    old = tuple(saved) if valid_bounds(saved) else None
    target = max(usable, key=lambda rect: _intersection(old, rect)) if old else usable[0]
    if old and _intersection(old, target) == 0:
        old = None
        target = usable[0]
    x, y, width, height = target
    pad = min(32, width // 10, height // 10)  # room for native title bar and borders
    avail_w, avail_h = width - 2 * pad, height - 2 * pad
    w = min(old[2] if old else preferred[0], avail_w)
    h = min(old[3] if old else preferred[1], avail_h)
    w, h = max(1, w), max(1, h)
    if old:
        wx = min(max(old[0], x + pad), x + width - pad - w)
        wy = min(max(old[1], y + pad), y + height - pad - h)
    else:
        wx, wy = x + (width - w) // 2, y + (height - h) // 2
    return wx, wy, w, h

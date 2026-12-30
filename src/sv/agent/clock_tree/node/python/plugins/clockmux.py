from __future__ import annotations

from .mux import BoundedMuxConfig


class ClockMuxConfig(BoundedMuxConfig):
    """Two-input clock selector."""

    channel_count = 2
    minimum_sources = 2

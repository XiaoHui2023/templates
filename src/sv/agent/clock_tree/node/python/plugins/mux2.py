from __future__ import annotations

from .mux import BoundedMuxConfig


class Mux2Config(BoundedMuxConfig):
    """Two-way clock selector with optional disconnected input one."""

    channel_count = 2
    minimum_sources = 1

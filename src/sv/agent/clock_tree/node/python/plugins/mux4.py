from __future__ import annotations

from .mux import BoundedMuxConfig


class Mux4Config(BoundedMuxConfig):
    """Four-way clock selector with sparse physical input keys."""

    channel_count = 4
    minimum_sources = 2

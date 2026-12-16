from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Iterator, Sequence

from diagnostics import InputLocation
from load.regmodel import FieldRef, RegModelIndex

if TYPE_CHECKING:
    from model.nodes import ExtraRegEntry


@dataclass(frozen=True)
class FieldPatch:
    field_ref: FieldRef
    value: int
    node_name: str
    note: str
    location: InputLocation


def bind_extra_regs(index: RegModelIndex, entries: Sequence[ExtraRegEntry]) -> tuple[FieldPatch, ...]:
    patches = []
    for idx, entry in enumerate(entries):
        location = ("extra_regs", idx)
        ref = index.resolve(entry.path, location=(*location, "path"), operation="write")
        value_location = (*location, "value")
        index.validate_value(ref, entry.value, location=value_location)
        patches.append(FieldPatch(ref, entry.value, "extra_regs", f"{entry.path}={entry.value}", value_location))
    return tuple(patches)


def visible_patches(patches: Sequence[FieldPatch], *, covered: int = 0) -> Iterator[FieldPatch]:
    """Keep only the last assignment to each bit of one register."""
    for patch in reversed(patches):
        ref = patch.field_ref
        mask = ref.effective_mask
        visible = mask & ~covered
        covered |= mask
        if visible == mask:
            yield patch
            continue
        while visible:
            lsb = (visible & -visible).bit_length() - 1
            end = lsb + 1
            while visible & (1 << end):
                end += 1
            width = end - lsb
            part_ref = replace(ref, offset=lsb - ref.field.lsb, width=width)
            value = (patch.value >> (lsb - ref.effective_lsb)) & ((1 << width) - 1)
            yield replace(patch, field_ref=part_ref, value=value, note="")
            visible &= ~part_ref.effective_mask

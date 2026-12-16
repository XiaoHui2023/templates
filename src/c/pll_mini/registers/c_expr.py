def shift_operand(literal: str, value: int, lsb: int) -> str:
    """Promote a signed C literal only when the shift reaches bit 31."""
    if 0 < value < 0x80000000 <= value << lsb:
        return f"(unsigned int){literal}"
    return literal

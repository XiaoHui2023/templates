"""Structured input errors shared by validation and generation."""

from pydantic import ValidationError
from pydantic_core import InitErrorDetails, PydanticCustomError

InputLocation = tuple[str | int, ...]


def reg_location(name: str, key: str | None = None) -> InputLocation:
    return ("nodes", name, "reg") if key is None else ("nodes", name, "regs", key)


def field_error(location: InputLocation, code: str, message: str, value: object) -> ValidationError:
    return ValidationError.from_exception_data("Input", [
        InitErrorDetails(
            type=PydanticCustomError(code, "{message}", {"message": message}),
            loc=location,
            input=value,
        )
    ])

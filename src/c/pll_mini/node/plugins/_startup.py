from pydantic import TypeAdapter


_BOOL = TypeAdapter(bool)


def apply_startup_value(values, field, binding):
    """Treat a configured value on a bound field as a required startup write."""
    if not isinstance(values, dict):
        return values
    values = dict(values)
    configured = values.get(field)
    unfix = values.get(f"unfix_{field}")
    if unfix is not None and _BOOL.validate_python(unfix):
        if not values.get(binding) or configured is not None or values.get(f"init_{field}") is not None:
            raise ValueError(f"unsupported_startup: unfix_{field} requires a binding and no designated value")
    if values.get(binding) and configured is not None:
        initial = f"init_{field}"
        if values.get(initial) is not None:
            raise ValueError(f"cannot combine {field} with {initial} on a register binding")
        values[initial] = values.pop(field)
    return values

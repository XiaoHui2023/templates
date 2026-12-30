from pydantic import TypeAdapter


_BOOL = TypeAdapter(bool)


def single_binding(values, role):
    bindings = values.get("regs")
    if bindings is not None and (not isinstance(bindings, dict) or bindings.keys() - {role}):
        raise ValueError(f"regs accepts only the {role!r} role")
    explicit = values.get("reg")
    named = (bindings or {}).get(role)
    if explicit and named and explicit != named:
        raise ValueError(f"reg and regs.{role} must refer to the same field")
    return explicit or named or ""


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

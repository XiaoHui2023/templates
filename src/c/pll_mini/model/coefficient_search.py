"""Finite coefficient selection from a plugin's device model."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from math import prod

Values = dict[str, int]
Number = int | Fraction
RateFunction = Callable[[int, Mapping[str, int]], Number]
Tolerance = tuple[int, int, int]


@dataclass(frozen=True)
class Coefficient:
    low: int
    high: int
    # Each role writes the logical coefficient plus its encoding offset.
    fields: tuple[tuple[str, int], ...]
    excluded: frozenset[int] = frozenset()

    def domain(self, capacities: Mapping[str, int]) -> range:
        low = max((self.low, *(-offset for _, offset in self.fields)))
        high = min((self.high, *(capacities[role] - offset for role, offset in self.fields)))
        return range(low, high + 1)


@dataclass(frozen=True)
class ScaledRate:
    numerator: str
    denominators: tuple[tuple[str, int], ...] = ()
    integer: bool = True

    def divisor(self, values: Mapping[str, int]) -> int:
        divisor = prod(values[name] + offset for name, offset in self.denominators)
        if divisor <= 0:
            raise ValueError("scaled frequency denominator must be positive")
        return divisor

    def __call__(self, ref: int, values: Mapping[str, int]) -> Number:
        divisor = self.divisor(values)
        numerator = ref * values[self.numerator]
        return numerator // divisor if self.integer else Fraction(numerator, divisor)

    def numerator_window(self, ref: int, divisor: int, target: int,
                         tolerance: Tolerance) -> tuple[int, int]:
        lo, hi, den = tolerance
        if self.integer:
            first_hz = max(1, (target * lo + den - 1) // den)
            last_hz = target * hi // den
            return div_up(first_hz * divisor, ref), ((last_hz + 1) * divisor - 1) // ref
        return (max(1, div_up(target * lo * divisor, den * ref)),
                target * hi * divisor // (den * ref))


def div_up(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


@dataclass(frozen=True)
class CoefficientProblem:
    coefficients: Mapping[str, Coefficient]
    rates: Mapping[str, ScaledRate | RateFunction]
    fixed: Mapping[str, int] = field(default_factory=dict)
    shared: tuple[str, ...] = ()
    relative_error: bool = False
    exact: bool = False
    legal: Callable[[Mapping[str, int]], bool] | None = None

    def written_roles(self) -> set[str]:
        roles = [*self.fixed, *(role for spec in self.coefficients.values() for role, _ in spec.fields)]
        if len(roles) != len(set(roles)):
            raise ValueError("multiple coefficient declarations write the same role")
        return set(roles)

    def encode(self, values: Mapping[str, int]) -> Values:
        return dict(self.fixed) | {
            role: values[name] + offset
            for name, spec in self.coefficients.items()
            for role, offset in spec.fields
        }

    def check_encoding(self, config: Mapping[str, int], ref: int, targets: Mapping[str, int],
                       tolerance: Tolerance) -> None:
        if any(config[role] != value for role, value in self.fixed.items()):
            raise ValueError("encoded fixed fields changed")
        values = {}
        for name, parameter in self.coefficients.items():
            decoded = {config[role] - offset for role, offset in parameter.fields}
            if not decoded and parameter.low == parameter.high:
                decoded.add(parameter.low)
            if len(decoded) != 1:
                raise ValueError(f"coefficient {name!r} has no consistent register encoding")
            value = decoded.pop()
            if not parameter.low <= value <= parameter.high or value in parameter.excluded:
                raise ValueError(f"coefficient {name!r} decoded outside its domain: {value}")
            values[name] = value
        if ((self.legal is not None and not self.legal(values))
                or self._errors(ref, targets, values, tolerance) is None):
            raise ValueError(f"encoded coefficients do not satisfy output targets: {values!r}")

    def select(self, ref: int, targets: Mapping[str, int], capacities: Mapping[str, int],
               tolerance: Tolerance) -> Values:
        if ref <= 0 or not targets or self.rates.keys() != targets.keys() or any(hz <= 0 for hz in targets.values()):
            raise ValueError("coefficient model requires a positive reference and a target for every output")
        tolerance = (1, 1, 1) if self.exact else tolerance
        domains = {k: spec.domain(capacities) for k, spec in self.coefficients.items()}
        if not self._uses_independent_scaled_rates():
            return self._best(
                (values for values in self._assignments(domains)
                 if self.legal is None or self.legal(values)),
                ref, targets, tolerance,
            )

        if len(targets) == 1:
            group, target = next(iter(targets.items()))
            return self._best(self._scaled(self.rates[group], ref, target, tolerance, domains),
                              ref, targets, tolerance)

        by_output = []
        missing = []
        for group, target in targets.items():
            rate = self.rates[group]
            options = {}
            for values in self._scaled(rate, ref, target, tolerance, domains):
                error = abs(rate(ref, values) - target)
                key = tuple(values[name] for name in self.shared)
                old = options.get(key)
                if old is None or error < old[0]:
                    options[key] = (error, values)
            if not options:
                missing.append(group)
            by_output.append(options)
        if missing:
            raise ValueError(f"no writable candidate for output(s) {missing!r}")
        common = set(by_output[0]).intersection(*by_output[1:])
        if not common:
            raise ValueError(f"no common writable coefficients for outputs {list(targets)!r}; shared={self.shared!r}")
        return self._best(
            ({k: v for options in by_output for k, v in options[key][1].items()} for key in sorted(common)),
            ref, targets, tolerance,
        )

    def _uses_independent_scaled_rates(self) -> bool:
        if self.legal is not None:
            return False
        names = []
        for rate in self.rates.values():
            if not isinstance(rate, ScaledRate):
                return False
            factors = (rate.numerator, *(key for key, _ in rate.denominators))
            if len(set(factors)) != len(factors):
                return False
            names.append(set(factors))
        if set.union(*names) != self.coefficients.keys():
            return False
        shared = set(self.shared)
        return len(names) == 1 or (
            len(shared) == len(self.shared)
            and all(shared <= keys for keys in names)
            and all(keys & other == shared for i, keys in enumerate(names) for other in names[i + 1:])
        )

    def _assignments(self, domains: Mapping[str, range]) -> Iterator[Values]:
        axes = tuple(domains)
        partial: Values = {}

        def visit(depth: int) -> Iterator[Values]:
            if depth == len(axes):
                yield partial.copy()
                return
            key = axes[depth]
            excluded = self.coefficients[key].excluded
            for value in domains[key]:
                if value not in excluded:
                    partial[key] = value
                    yield from visit(depth + 1)

        if all(domains.values()):
            yield from visit(0)

    def _scaled(self, rate: ScaledRate, ref: int, target: int, tolerance: Tolerance,
                domains: Mapping[str, range]) -> Iterator[Values]:
        domains_for_divisors = {key: domains[key] for key, _ in rate.denominators}
        domain = domains[rate.numerator]
        excluded = self.coefficients[rate.numerator].excluded
        for values in self._assignments(domains_for_divisors):
            lo, hi = rate.numerator_window(ref, rate.divisor(values), target, tolerance)
            for numerator in range(max(lo, domain.start), min(hi + 1, domain.stop)):
                if numerator not in excluded:
                    yield values | {rate.numerator: numerator}

    def _best(self, candidates: Iterator[Values], ref: int, targets: Mapping[str, int],
              tolerance: Tolerance) -> Values:
        best: Values | None = None
        best_rank = None
        for values in candidates:
            errors = self._errors(ref, targets, values, tolerance)
            if errors is None:
                continue
            rank = (max(errors),) if self.relative_error else (sum(errors), max(errors))
            if best_rank is None or rank < best_rank:
                best, best_rank = values, rank
                if not any(rank):
                    break
        if best is None:
            raise ValueError("no writable coefficients within tolerance")
        return best

    def _errors(self, ref: int, targets: Mapping[str, int], values: Mapping[str, int],
                tolerance: Tolerance) -> list[Number] | None:
        lo, hi, den = (1, 1, 1) if self.exact else tolerance
        errors = []
        for group, target in targets.items():
            actual = self.rates[group](ref, values)
            if actual <= 0 or not lo * target <= den * actual <= hi * target:
                return None
            error = abs(actual - target)
            errors.append(Fraction(error, target) if self.relative_error else error)
        return errors

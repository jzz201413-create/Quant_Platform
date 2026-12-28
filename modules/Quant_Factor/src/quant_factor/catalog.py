"""Deterministic candidate library using Qlib's public Alpha158 definitions."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Factor:
    name: str
    expression: str
    family: str


def build_catalog(alpha158: bool = True, windows=(5, 10, 20, 60), fundamental_fields=()) -> list[Factor]:
    """Only construct backward-looking features; no user expression eval."""
    out = []
    if alpha158:
        from qlib.contrib.data.loader import Alpha158DL

        fields, names = Alpha158DL.get_feature_config()
        if len(names) != 158:
            raise RuntimeError(f"Expected Qlib Alpha158, found {len(names)}")
        out.extend(Factor(name, expr, "alpha158") for expr, name in zip(fields, names))
    for n in sorted(set(windows)):
        if not isinstance(n, int) or isinstance(n, bool) or n < 2 or n > 252:
            raise ValueError("Windows must be integers between 2 and 252")
        out.extend([
            Factor(f"MOM_{n}", f"$close/Ref($close,{n})-1", "momentum"),
            Factor(f"REV_{n}", f"Ref($close,{n})/$close-1", "reversal"),
            Factor(f"VOL_{n}", f"Std($close/Ref($close,1)-1,{n})", "volatility"),
            Factor(f"VOLUME_REL_{n}", f"$volume/(Mean($volume,{n})+1e-12)", "liquidity"),
            Factor(f"PRICE_RANGE_{n}", f"(Max($high,{n})-Min($low,{n}))/$close", "range"),
        ])
    for field in fundamental_fields:
        if not isinstance(field,str) or not re.fullmatch(r"[a-z][a-z0-9_]*_[qa]",field):
            raise ValueError(f"Invalid PIT field name: {field!r}")
        out.append(Factor(f"PIT_{field.upper()}", f"P($${field})", "fundamental"))
    if not out:
        raise ValueError("No factors requested")
    if len({x.name for x in out}) != len(out):
        raise ValueError("Duplicate factor names")
    return out

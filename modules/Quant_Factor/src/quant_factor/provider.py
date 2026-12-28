"""Qlib data adapter: one implementation of the factor data contract."""
import re
import numpy as np
import pandas as pd
from .catalog import Factor
from .config import RunConfig



def resolve_catalog(provider_uri, factors):
    """Inspect native Qlib daily fields; never infer unsupported fields (e.g. VWAP)."""
    root = provider_uri / "features"
    if not root.is_dir():
        raise FileNotFoundError(root)
    field_sets = [
        {p.name.removesuffix(".day.bin") for p in d.glob("*.day.bin")}
        for d in root.iterdir() if d.is_dir()
    ]
    if not field_sets:
        raise ValueError("No native daily Qlib feature directories")
    common = set.intersection(*field_sets)
    if "close" not in common:
        raise ValueError("Every provider instrument must have close for forward labels")
    pit_root=provider_uri/"financial"
    # A field can be used if at least one market instrument has both native
    # PIT files; absent observations remain NaN and are evaluated by coverage.
    market_ids={d.name.lower() for d in root.iterdir() if d.is_dir()}
    pit_available=set()
    if pit_root.is_dir():
        for d in pit_root.iterdir():
            if d.is_dir() and d.name.lower() in market_ids:
                pit_available.update(p.stem for p in d.glob("*.data") if p.with_suffix(".index").is_file())
    active, excluded = [], {}
    for factor in factors:
        required = set(re.findall(r"(?<!\$)\$(?!\$)([a-zA-Z_][a-zA-Z_0-9]*)", factor.expression))
        required_pit = set(re.findall(r"\$\$([a-zA-Z_][a-zA-Z_0-9]*)",factor.expression))
        missing = sorted(required-common)+["PIT:"+f for f in sorted(required_pit-pit_available)]
        if missing:
            excluded[factor.name] = missing
        else:
            active.append(factor)
    if not active:
        raise ValueError("No candidates supported by provider fields")
    return active, excluded


def load_panel(config: RunConfig, factors: list[Factor]):
    import qlib
    from qlib.data import D

    if not config.provider_uri.is_dir():
        raise FileNotFoundError(config.provider_uri)
    qlib.init(provider_uri=str(config.provider_uri), region=config.region, kernels=config.kernels)
    universe = D.instruments(config.instruments) if isinstance(config.instruments, str) else config.instruments
    calendar = pd.DatetimeIndex(D.calendar(freq="day"))
    fields = [f.expression for f in factors] + [config.label_expression]
    panel = D.features(
        universe,
        fields,
        start_time=config.segments["train"][0],
        end_time=config.segments["test"][1],
        freq="day",
    )
    if panel.empty:
        raise ValueError("Qlib returned no observations")
    panel.columns = [f.name for f in factors] + ["label"]
    if set(panel.index.names) != {"datetime", "instrument"}:
        raise ValueError(f"Unexpected Qlib index: {panel.index.names}")
    panel = panel.reorder_levels(["datetime", "instrument"]).sort_index()
    if panel.index.has_duplicates:
        raise ValueError("Duplicate date/instrument records")
    panel = panel.replace([np.inf, -np.inf], np.nan)
    dates = panel.index.get_level_values("datetime")
    if not dates.isin(calendar).all():
        raise ValueError("Panel dates not in trading calendar")
    return panel, calendar

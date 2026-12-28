"""Validated JSON config, optionally derived from Quant_Data's Qlib export."""
from dataclasses import dataclass
from pathlib import Path
import json
import re
import pandas as pd


@dataclass(frozen=True)
class RunConfig:
    provider_uri: Path
    instruments: str | list[str]
    segments: dict[str, tuple[str, str]]
    data_version: str
    region: str = "cn"
    entry_lag: int = 1
    holding_days: int = 1
    min_assets: int = 5
    min_days: int = 20
    min_coverage: float = .8
    max_correlation: float = .9
    top_k: int = 20
    alpha158: bool = True
    windows: tuple[int, ...] = (5, 10, 20, 60)
    kernels: int = 1
    fundamental_fields: tuple[str, ...] = ()

    def __post_init__(self):
        if (not isinstance(self.fundamental_fields,(list,tuple)) or
                any(not isinstance(f,str) or not re.fullmatch(r"[a-z][a-z0-9_]*_[qa]", f) for f in self.fundamental_fields)
                or len(self.fundamental_fields)!=len(set(self.fundamental_fields))):
            raise ValueError("fundamental_fields must be unique Qlib PIT field names with _q/_a suffix")
        if self.region not in {"cn", "us"}:
            raise ValueError("region must be cn or us")
        if not self.data_version.strip():
            raise ValueError("data_version required")
        if isinstance(self.instruments, str):
            if not self.instruments.strip():
                raise ValueError("instruments required")
        elif not self.instruments or any(not isinstance(x, str) or not x for x in self.instruments):
            raise ValueError("instruments must be a name or a nonempty list")
        prev = None
        if set(self.segments) != {"train", "valid", "test"}:
            raise ValueError("Require train, valid, test segments")
        for name in ("train", "valid", "test"):
            start, end = map(pd.Timestamp, self.segments[name])
            if start > end or (prev is not None and start <= prev):
                raise ValueError("Segments must be strictly ordered and non-overlapping")
            prev = end
        for name, lower in (("entry_lag",1),("holding_days",1),("min_assets",3),("min_days",2),("top_k",1),("kernels",1)):
            value = getattr(self, name)
            if type(value) is not int or value < lower:
                raise ValueError(f"{name} must be an integer >= {lower}")
        if not 0 <= self.min_coverage <= 1 or not 0 < self.max_correlation <= 1:
            raise ValueError("Invalid coverage/correlation threshold")

    @property
    def label_expression(self):
        return f"Ref($close,-{self.entry_lag+self.holding_days})/Ref($close,-{self.entry_lag})-1"

    @property
    def label_offset(self):
        return self.entry_lag + self.holding_days



def _quant_data_instrument(code: str) -> str:
    """Translate Quant_Data's six-digit stock IDs to Qlib native IDs."""
    if not isinstance(code, str):
        raise ValueError("Quant_Data instrument must be a string")
    text = code.upper().strip()
    if len(text) == 8 and text[:2] in {"SH", "SZ", "BJ"} and text[2:].isdigit():
        return text
    if len(text) != 6 or not text.isdigit():
        raise ValueError(f"Invalid Quant_Data instrument: {code!r}")
    if text.startswith(("6", "9")):
        return "SH" + text
    if text.startswith(("0", "2", "3")):
        return "SZ" + text
    if text.startswith(("4", "8")):
        return "BJ" + text
    raise ValueError(f"Unsupported exchange for Quant_Data instrument: {code!r}")


def load_config(path: Path) -> RunConfig:
    path = path.resolve()
    raw = json.loads(path.read_text(encoding="utf-8"))
    if "quant_data_config" in raw:
        source = Path(raw.pop("quant_data_config")).expanduser()
        source = source if source.is_absolute() else path.parent / source
        exported = json.loads(source.read_text(encoding="utf-8"))
        raw = {
            "provider_uri": exported["qlib_init"]["provider_uri"],
            "region": exported["qlib_init"]["region"],
            "instruments": [_quant_data_instrument(x) for x in exported["dataset"]["instruments"]],
            "segments": exported["dataset"]["segments"],
            **raw,
        }
    provider = Path(raw.pop("provider_uri")).expanduser()
    raw["provider_uri"] = provider if provider.is_absolute() else (path.parent / provider).resolve()
    raw["segments"] = {k: tuple(v) for k,v in raw["segments"].items()}
    return RunConfig(**raw)

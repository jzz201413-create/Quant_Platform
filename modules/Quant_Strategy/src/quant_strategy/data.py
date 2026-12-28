"""Verified model artifacts and canonical Quant_Data bars."""
import hashlib
import json
from pathlib import Path
from dataclasses import dataclass
import re
import numpy as np
import pandas as pd

def sha256(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""): h.update(chunk)
    return h.hexdigest()

def load_scores(path):
    path=Path(path)
    manifest=json.loads((path/"manifest.json").read_text(encoding="utf-8"))
    if manifest.get("artifact_type")!="multifactor_model_run" or manifest.get("test_used_in_fit") is not False:
        raise ValueError("Require a verified held-out Quant_Factor model run")
    if manifest.get("training_split")!="train" or manifest.get("preprocessing_fit_split")!="train":
        raise ValueError("Incompatible upstream training provenance")
    for name in ("predictions.parquet","test_predictions.parquet"):
        if sha256(path/name)!=manifest["checksums"].get(name): raise ValueError(f"Prediction checksum mismatch: {name}")
    frame=pd.read_parquet(path/"predictions.parquet").sort_index()
    test=pd.read_parquet(path/"test_predictions.parquet").sort_index()
    if frame.index.names!=["datetime","instrument"] or frame.index.has_duplicates:
        raise ValueError("Prediction index must be unique (datetime,instrument)")
    if not frame.columns.is_unique or set(frame.columns)!=set(manifest["model_parameters"]):
        raise ValueError("Model columns do not match manifest")
    if not pd.api.types.is_datetime64_any_dtype(frame.index.get_level_values("datetime")):
        raise ValueError("Prediction datetime invalid")
    if any(not isinstance(s,str) or not re.fullmatch(r"(SH|SZ|BJ)\d{6}",s) for s in frame.index.get_level_values("instrument").unique()):
        raise ValueError("Invalid Qlib A-share instrument ID")
    if len(frame)==0 or not np.isfinite(frame.to_numpy(dtype=float)).all():
        raise ValueError("Missing/nonfinite model scores")
    segments=manifest["segments"]
    if set(segments)!={"train","valid","test"}: raise ValueError("Missing chronology")
    last=None
    for split in ("train","valid","test"):
        a,b=map(pd.Timestamp,segments[split])
        if a>b or (last is not None and a<=last): raise ValueError("Overlapping splits")
        last=b
    dates=frame.index.get_level_values("datetime")
    a,b=map(pd.Timestamp,segments["test"])
    expected=frame.loc[(dates>=a)&(dates<=b)]
    pd.testing.assert_frame_equal(expected,test,check_exact=True)
    return frame,manifest,sha256(path/"manifest.json")

def load_calendar(path):
    path=Path(path)
    if path.suffix.lower()==".txt":
        cal=pd.DatetimeIndex(pd.to_datetime(path.read_text().splitlines()))
    else:
        df=pd.read_csv(path)
        cal=pd.DatetimeIndex(pd.to_datetime(df["trade_date"] if "trade_date" in df else df["date"]))
    if cal.has_duplicates or cal.hasnans: raise ValueError("Bad exchange calendar")
    return cal.sort_values()

def _read_bars(directory,symbol,adjustment):
    file=Path(directory)/f"{symbol[2:]}.parquet"
    if not file.is_file(): raise FileNotFoundError(f"Missing {adjustment} market file for {symbol}")
    df=pd.read_parquet(file)
    if not {"trade_date","symbol","adjust","open","high","low","close","volume"}.issubset(df):
        raise ValueError(f"Unexpected canonical market schema: {file.name}")
    if not df.symbol.astype(str).str.zfill(6).eq(symbol[2:]).all(): raise ValueError("Market symbol mismatch")
    if not df.adjust.astype(str).str.lower().eq(adjustment).all(): raise ValueError("Adjustment mismatch")
    df["trade_date"]=pd.to_datetime(df["trade_date"]).dt.normalize()
    if df.trade_date.duplicated().any() or df.trade_date.isna().any(): raise ValueError("Duplicate/invalid market dates")
    df=df.set_index("trade_date").sort_index()
    for col in ("open","high","low","close","volume","amount","change_pct"):
        if col not in df: df[col]=np.nan
        df[col]=pd.to_numeric(df[col],errors="coerce").replace([np.inf,-np.inf],np.nan)
    return df,file

@dataclass
class Market:
    dates: pd.DatetimeIndex
    symbols: list[str]
    adjusted: pd.DataFrame
    raw: dict[str,pd.DataFrame]
    hashes: dict[str,str]
    benchmark_close: pd.Series|None=None

def load_market(config,symbols):
    cal=load_calendar(config.calendar)
    adjusted={}; raw={}; hashes={"calendar":sha256(config.calendar)}
    for s in sorted(symbols):
        r,rpath=_read_bars(config.raw_dir,s,"raw")
        a,apath=_read_bars(config.qfq_dir,s,"qfq")
        if not r.index.isin(cal).all() or not a.index.isin(cal).all(): raise ValueError("Bars outside master exchange calendar")
        adjusted[s]=a.close.where(a.close>0).reindex(cal)
        raw[s]=r.reindex(cal)
        hashes[f"raw/{rpath.name}"]=sha256(rpath);hashes[f"qfq/{apath.name}"]=sha256(apath)
    bench=None
    if config.benchmark:
        bp=config.benchmark
        b=pd.read_parquet(bp) if bp.suffix==".parquet" else pd.read_csv(bp)
        date="trade_date" if "trade_date" in b else "date"
        b[date]=pd.to_datetime(b[date]).dt.normalize()
        if b[date].isna().any() or b[date].duplicated().any(): raise ValueError("Invalid benchmark dates")
        bench=b.set_index(date)["close"].astype(float).reindex(cal)
        hashes["benchmark"]=sha256(bp)
    return Market(cal,sorted(symbols),pd.DataFrame(adjusted,index=cal),raw,hashes,bench)

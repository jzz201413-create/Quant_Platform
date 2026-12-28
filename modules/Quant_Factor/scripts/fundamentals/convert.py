#!/usr/bin/env python3
"""Local financial statement normalization + Quant_Data export adapters.

Vendor records are latest available snapshots, not a complete PIT revision history.
Never pretend the current version was known on the original notice date.
"""
from dataclasses import asdict
from pathlib import Path
import argparse
import json
import math
import hashlib
import numpy as np
import pandas as pd
from output_management.adapters import CsvTargetAdapter, ParquetTargetAdapter, QlibTargetAdapter

from quant_factor.fundamentals import extract, make_events

def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--source",type=Path,required=True)
    ap.add_argument("--output",type=Path,required=True)
    a=ap.parse_args()
    source=a.source.resolve(); root=a.output.resolve()
    root.mkdir(parents=True,exist_ok=False)
    statements,quarantine,duplicates=extract(source)
    events=make_events(statements)
    st_dir=root/"statements_parquet";ev_dir=root/"factor_events_parquet"
    for d in (st_dir,ev_dir): d.mkdir()
    for instrument,part in statements.groupby("instrument"):
        part.to_parquet(st_dir/f"{instrument}.parquet",index=False)
    for instrument,part in events.groupby("instrument"):
        part.to_parquet(ev_dir/f"{instrument}.parquet",index=False)
    # Reuse Quant_Data's actual generic target adapters; price adjustment metadata
    # is merely required by their market-oriented interface and has no meaning for reports.
    targets={}
    for name,d in (("statements",st_dir),("factor_events",ev_dir)):
        targets[name+"_csv"]=asdict(CsvTargetAdapter().convert(d,root/(name+"_csv"),adjustment="raw",options={}))
    targets["factor_events_portable_parquet"]=asdict(ParquetTargetAdapter().convert(ev_dir,root/"portable_parquet",adjustment="raw",options={}))
    if list((source/"l1_parquet").glob("*.parquet")):
        targets["qlib_l1"]=asdict(QlibTargetAdapter().convert(source/"l1_parquet",root/"qlib_provider",adjustment="qfq",options={}))
    else:
        (root/"qlib_provider").mkdir()
        targets["qlib_l1"]={"status":"NO_MARKET_DATA"}
    manifest={"schema_version":1,"statement_rows":len(statements),"event_rows":len(events),
              "instruments":sorted(events.instrument.unique().tolist()),"fields":sorted(events.field.unique().tolist()),
              "period_start":str(statements.report_period.min().date()),"period_end":str(statements.report_period.max().date()),
              "first_usable_date":events.date.min(),"last_usable_date":events.date.max(),
              "quarantine":quarantine,"duplicate_latest_only_count":duplicates,"targets":targets,
              "source_snapshot_warning":"Latest vendor versions only. Available_date is later of reported notice and vendor update plus one calendar day; true historical revision completeness is not established.",
              "raw_sha256":{p.name:checksum(p) for p in sorted((source/"raw").glob("*.json"))}}
    (root/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({k:v for k,v in manifest.items() if k not in {"raw_sha256","quarantine"}},ensure_ascii=False,indent=2))
if __name__=="__main__":
    main()

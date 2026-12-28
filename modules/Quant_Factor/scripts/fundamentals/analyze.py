#!/usr/bin/env python3
"""Local Qlib PIT readback, no-lookahead audit and exploratory single-factor IC."""
from pathlib import Path
import argparse
import json
import numpy as np
import pandas as pd
import os
os.environ["MLFLOW_DISABLE_TELEMETRY"]="true"
import qlib
from qlib.data import D
from quant_factor.evaluate import daily_metrics,summarize,eligible_dates

def expected_series(event_rows,dates):
    """Independent event-time as-of oracle: latest available report period, never latest revision before its usable date."""
    rows=event_rows.sort_values(["date","period"])
    iterator=iter(rows.itertuples(index=False))
    current=next(iterator,None)
    latest={}
    values=[]
    for date in dates:
        while current is not None and pd.Timestamp(current.date)<=date:
            latest[current.period]=current.value
            current=next(iterator,None)
        values.append(latest[max(latest)] if latest else np.nan)
    return np.asarray(values,dtype=float)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--converted",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--min-assets",type=int,default=5)
    args=p.parse_args()
    root=args.converted.resolve();out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    manifest=json.loads((root/"manifest.json").read_text())
    events=pd.concat([pd.read_parquet(path) for path in (root/"factor_events_parquet").glob("*.parquet")],ignore_index=True)
    symbols=manifest["instruments"]; fields=manifest["fields"]
    qlib.init(provider_uri=str(root/"qlib_provider"),region="cn",kernels=1)
    cal=pd.DatetimeIndex(D.calendar(freq="day"))
    expr=[f"P($${field}_q)" for field in fields]+["$close","Ref($close,-2)/Ref($close,-1)-1"]
    panel=D.features(symbols,expr,start_time=str(cal.min().date()),end_time=str(cal.max().date()),freq="day")
    panel.columns=fields+["close","label"]
    panel=panel.reorder_levels(["datetime","instrument"]).sort_index().replace([np.inf,-np.inf],np.nan)
    audits=[]
    for symbol in symbols:
        subset=panel.xs(symbol,level="instrument").sort_index()
        for field in fields:
            available=events.loc[(events.instrument==symbol)&(events.field==field)]
            expected=expected_series(available,subset.index)
            actual=subset[field].to_numpy(dtype=float)
            valid=np.isclose(expected,actual,rtol=5e-6,atol=1e-8,equal_nan=True)
            audits.append({"instrument":symbol,"field":field,"cells":len(valid),"matched":int(valid.sum()),
                           "before_first_disclosure_nonnull":int(np.sum(np.isnan(expected)&np.isfinite(actual))),
                           "nonnull":int(np.isfinite(actual).sum())})
    audit=pd.DataFrame(audits)
    audit.to_csv(out/"pit_readback_audit.csv",index=False)
    if not (audit.cells==audit.matched).all():
        raise RuntimeError(f"PIT readback failed: {(audit.cells-audit.matched).sum()} mismatches")
    # Label-free panel is the only feature contract available to downstream models.
    panel[fields].to_parquet(out/"fundamental_daily_features.parquet")
    splits={"train":("2022-01-01","2024-12-31"),"valid":("2025-01-01","2025-12-31"),"test":("2026-01-01",str(cal.max().date()))}
    # Require a current quote and label outcomes within each split (two-session purge).
    metrics=[]; summaries=[]
    for name,(start,end) in splits.items():
        dates=eligible_dates(cal,start,end,2)
        sample=panel.loc[panel.index.get_level_values("datetime").isin(dates)&panel.close.notna(),fields+["label"]]
        d=daily_metrics(sample,fields,args.min_assets)
        d["split"]=name
        metrics.append(d);summaries.append(summarize(d,name))
    pd.concat(metrics,ignore_index=True).to_parquet(out/"daily_ic.parquet",index=False)
    summary=pd.concat(summaries,ignore_index=True)
    summary.to_csv(out/"fundamental_ic_summary.csv",index=False)
    report=summary.pivot(index="factor",columns="split",values=["ic","rank_ic","icir","rank_icir","coverage","valid_days"])
    report.columns=[f"{segment}_{metric}" for metric,segment in report.columns]
    report["train_abs_rank_ic"]=report.train_rank_ic.abs()
    report.sort_values("train_abs_rank_ic",ascending=False,kind="stable").to_csv(out/"single_factor_report.csv")
    result={"stocks":len(symbols),"fields":len(fields),"market_rows":len(panel),"pit_cells_checked":int(audit.cells.sum()),
            "pit_cells_matched":int(audit.matched.sum()),"premature_nonnull":int(audit.before_first_disclosure_nonnull.sum()),
            "min_assets":args.min_assets,"splits":splits,"label":"close t+2 / close t+1 - 1",
            "warning":"Exploratory nonrepresentative six-stock sample, latest vendor revisions only, no profitability or validated historical alpha claim."}
    (out/"analysis_manifest.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if __name__=="__main__":
    main()

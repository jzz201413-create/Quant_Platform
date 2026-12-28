#!/usr/bin/env python3
"""Small, bounded public financial-statement pilot; no repository changes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import argparse
import json
import re
import time
import pandas as pd
from bs4 import BeautifulSoup
from akshare.stock.finance.stock_three_report_em import http
from providers.market.akshare import AKShareMarketProvider

BASE="https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis"
KIND={"balance":"zcfzb","income":"lrb","cashflow":"xjllb"}
DEFAULT=("SH600519","SZ000858","SZ000333","SH600900","SZ002415","SH600276")

def get(path,params):
    last=None
    for attempt in range(2):
        try:
            r=http.get(f"{BASE}/{path}",params=params,timeout=20)
            r.raise_for_status()
            return r
        except Exception as exc:
            last=exc
            if attempt==0:
                time.sleep(1.5)
    raise RuntimeError(f"{path}: {last}")

def fetch_symbol(symbol,periods,root,market_start,market_end):
    result={"symbol":symbol,"statements":{}}
    try:
        html=get("Index",{"type":"web","code":symbol.lower()})
        ctype=BeautifulSoup(html.text,"lxml").find(attrs={"id":"hidctype"})["value"]
        for table,kind in KIND.items():
            path=root/"raw"/f"{symbol}_{table}.json"
            if path.exists():
                cached=json.loads(path.read_text())
                if cached.get("requested_periods")!=periods:
                    raise ValueError("Cached report dates differ; select a new output directory")
                if not cached.get("errors"):
                    rows=cached["rows"]
                    result["statements"][table]={"rows":len(rows),"cached":True}
                    continue
            rows=[]; errors=[]
            for start in range(0,len(periods),5):
                block=periods[start:start+5]
                try:
                    response=get(f"{kind}AjaxNew",{"companyType":ctype,"reportDateType":"0","reportType":"1",
                                                  "dates":",".join(block),"code":symbol})
                    data=response.json().get("data")
                    if not isinstance(data,list):
                        raise ValueError("No data array")
                    rows.extend(data)
                except Exception as exc:
                    errors.append({"periods":block,"error":str(exc)[:300]})
                time.sleep(.2)
            record={"symbol":symbol,"table":table,"source_url":f"{BASE}/{kind}AjaxNew",
                    "requested_periods":periods,"retrieved_at":datetime.now(timezone.utc).isoformat(),"errors":errors,"rows":rows}
            path.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
            result["statements"][table]={"rows":len(rows),"errors":errors}
            print(symbol,table,len(rows),"errors",len(errors),flush=True)
    except Exception as exc:
        result["statement_error"]=str(exc)[:400]
    try:
        path=root/"l1_parquet"/f"{symbol[2:]}.parquet"
        if not path.exists():
            frame=AKShareMarketProvider().fetch_daily(symbol,market_start,market_end,"qfq")
            if frame.empty:
                raise ValueError("No daily data returned")
            frame.to_parquet(path,index=False)
        frame=pd.read_parquet(path)
        result["l1_rows"]=len(frame)
        print(symbol,"L1 rows",len(frame),flush=True)
    except Exception as exc:
        result["l1_error"]=str(exc)[:500]
        print(symbol,"L1 error",result["l1_error"],flush=True)
    return result

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--output",type=Path,required=True)
    ap.add_argument("--symbols",nargs="+",default=DEFAULT)
    ap.add_argument("--start",default="2022-01-01")
    ap.add_argument("--end",default="2026-12-28")
    ap.add_argument("--workers",type=int,default=3)
    args=ap.parse_args()
    if len(set(args.symbols)) != len(args.symbols) or any(not re.fullmatch(r"(SH|SZ|BJ)\d{6}",s) for s in args.symbols):
        raise ValueError("Use unique SH/SZ/BJ-prefixed six-digit A-share codes")
    if not 1 <= args.workers <= 3:
        raise ValueError("Use 1–3 workers")
    root=args.output.resolve()
    for name in ("raw","l1_parquet"):
        (root/name).mkdir(parents=True,exist_ok=True)
    periods=pd.date_range(args.start,args.end,freq="QE-DEC").strftime("%Y-%m-%d").tolist()[::-1]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results=list(pool.map(lambda s:fetch_symbol(s,periods,root,args.start,args.end),args.symbols))
    (root/"collection_manifest.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(results,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()

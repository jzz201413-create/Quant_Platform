"""Normalize latest financial statements and emit conservatively dated factor events.

Do not treat vendor latest snapshots as a complete historical revision archive.
FinanceToolkit's unmodified MIT-licensed profitability and liquidity models
are imported directly; this module supplies source/TTM/availability semantics.
"""
import json
import math
import numpy as np
import pandas as pd
from ._vendor.financetoolkit import profitability_model as profitlib, liquidity_model as liquidlib

FIELDS = {
    "balance": {"assets":"TOTAL_ASSETS","equity":"TOTAL_EQUITY","parent_equity":"TOTAL_PARENT_EQUITY",
                "liabilities":"TOTAL_LIABILITIES","current_assets":"TOTAL_CURRENT_ASSETS","current_liabilities":"TOTAL_CURRENT_LIAB"},
    "income": {"revenue":"TOTAL_OPERATE_INCOME","cogs":"OPERATE_COST","net_profit":"NETPROFIT",
               "operating_profit":"OPERATE_PROFIT","parent_profit":"PARENT_NETPROFIT"},
    "cashflow": {"operating_cashflow":"NETCASH_OPERATE","capex":"CONSTRUCT_LONG_ASSET"}
}

def ts(value):
    timestamp=pd.to_datetime(value,errors="coerce")
    return pd.Timestamp(timestamp).normalize() if pd.notna(timestamp) else pd.NaT

def number(value):
    try:
        result=float(value)
        return result if math.isfinite(result) else np.nan
    except (ValueError,TypeError):
        return np.nan

def extract(root):
    records=[]; quarantine=[]
    for path in sorted((root/"raw").glob("*.json")):
        doc=json.loads(path.read_text(encoding="utf-8"))
        for row in doc["rows"]:
            period,notice,update=(ts(row.get(k)) for k in ("REPORT_DATE","NOTICE_DATE","UPDATE_DATE"))
            reason=None
            if pd.isna(period) or not period.is_quarter_end:
                reason="invalid_report_period"
            elif pd.isna(notice) or pd.isna(update):
                reason="missing_notice_or_update"
            elif notice<period or update<period:
                reason="date_before_report_period"
            elif row.get("SECURITY_CODE")!=doc["symbol"][2:]:
                reason="instrument_mismatch"
            elif row.get("CURRENCY")!="CNY":
                reason="missing_or_non_CNY_currency"
            elif max(notice,update) > pd.Timestamp(doc["retrieved_at"]).tz_convert("Asia/Shanghai").normalize().tz_localize(None):
                reason="date_after_retrieval"
            if reason:
                quarantine.append({"symbol":doc["symbol"],"table":doc["table"],"report":str(period),"reason":reason})
                continue
            item={"instrument":doc["symbol"],"statement":doc["table"],"report_period":period,
                  "notice_date":notice,"vendor_update_date":update,"available_date":max(notice,update)+pd.Timedelta(days=1),
                  "currency":"CNY","retrieved_at":doc["retrieved_at"],"source":"Eastmoney_public_financial_reports_latest_snapshot"}
            item.update({canonical:number(row.get(field)) for canonical,field in FIELDS[doc["table"]].items()})
            records.append(item)
    if not records:
        raise RuntimeError("No validated financial records")
    frame=pd.DataFrame(records).sort_values(["instrument","statement","report_period","available_date"])
    keys=["instrument","statement","report_period"]
    duplicates=int(frame.duplicated(keys).sum())
    if duplicates:
        frame=frame.drop_duplicates(keys,keep="last")
    return frame,quarantine,duplicates

def make_events(frame):
    """Generate report-period factor observations with explicit availability of every input."""
    events=[]
    for instrument,subset in frame.groupby("instrument"):
        rows={(r.statement,r.report_period):r for r in subset.itertuples(index=False)}
        periods=sorted(subset.report_period.unique())
        for raw_period in periods:
            period=pd.Timestamp(raw_period)
            quarter=(period.month-1)//3+1
            prior=period-pd.DateOffset(years=1)
            prior_fy=pd.Timestamp(period.year-1,12,31)
            def single(table,key,p=period):
                r=rows.get((table,p))
                if r is None:
                    return None
                val=number(getattr(r,key,np.nan))
                if not np.isfinite(val):
                    return None
                return (val,r.available_date)
            def ttm(table,key):
                current=single(table,key)
                if quarter==4:
                    return current
                previous_year=single(table,key,prior_fy)
                previous_ytd=single(table,key,prior)
                if any(x is None for x in (current,previous_year,previous_ytd)):
                    return None
                return (current[0]+previous_year[0]-previous_ytd[0],max(x[1] for x in (current,previous_year,previous_ytd)))
            def linear(a,b,sign):
                if a is None or b is None:
                    return None
                return (a[0]+sign*b[0],max(a[1],b[1]))
            def ratio(a,b):
                if a is None or b is None or b[0]<=0:
                    return None
                return (a[0]/b[0],max(a[1],b[1]))
            def growth(a,b):
                return ratio(linear(a,b,-1),b)
            def calc(function, *items, positive_denominator=False):
                if any(item is None for item in items):
                    return None
                if positive_denominator and items[-1][0] <= 0:
                    return None
                value = function(*(item[0] for item in items))
                return (value, max(item[1] for item in items))
            def average(a,b):
                if a is None or b is None:
                    return None
                return ((a[0]+b[0])/2,max(a[1],b[1]))
            def emit(field,value):
                if value is None or not np.isfinite(value[0]):
                    return
                events.append({"instrument":instrument,"date":value[1].strftime("%Y-%m-%d"),
                               "period":period.year*100+quarter,"field":field,"value":value[0],"report_period":period})
            assets=single("balance","assets")
            equity=single("balance","equity")
            parent_equity=single("balance","parent_equity")
            liabilities=single("balance","liabilities")
            rev=ttm("income","revenue")
            profit=ttm("income","net_profit")
            parent_profit=ttm("income","parent_profit")
            cost=ttm("income","cogs")
            op=ttm("income","operating_profit")
            ocf=ttm("cashflow","operating_cashflow")
            capex=ttm("cashflow","capex")
            emit("fund_debt_assets",ratio(liabilities,assets))
            emit("fund_debt_equity",ratio(liabilities,equity))
            emit("fund_current_ratio",calc(liquidlib.get_current_ratio,single("balance","current_assets"),single("balance","current_liabilities"),positive_denominator=True))
            emit("fund_roe_ttm",ratio(parent_profit,parent_equity))
            emit("fund_roa_ttm",ratio(profit,assets))
            emit("fund_gross_margin_ttm",calc(profitlib.get_gross_margin,rev,cost) if rev is not None and rev[0]>0 else None)
            emit("fund_operating_margin_ttm",calc(profitlib.get_operating_margin,op,rev,positive_denominator=True))
            emit("fund_net_margin_ttm",calc(profitlib.get_net_profit_margin,profit,rev,positive_denominator=True))
            emit("fund_ocf_margin_ttm",ratio(ocf,rev))
            emit("fund_ocf_profit_ttm",calc(profitlib.get_income_quality_ratio,ocf,profit,positive_denominator=True))
            emit("fund_fcf_assets_ttm",ratio(linear(ocf,capex,-1),assets))
            emit("fund_accruals_assets_ttm",ratio(linear(profit,ocf,-1),assets))
            emit("fund_revenue_yoy",growth(single("income","revenue"),single("income","revenue",prior)))
            emit("fund_parent_profit_yoy",growth(single("income","parent_profit"),single("income","parent_profit",prior)))
            emit("fund_asset_growth_yoy",growth(assets,single("balance","assets",prior)))
            avg_assets=average(assets,single("balance","assets",prior))
            avg_parent_eq=average(parent_equity,single("balance","parent_equity",prior))
            emit("fund_roe_ttm_avg",calc(profitlib.get_return_on_equity,parent_profit,avg_parent_eq,positive_denominator=True))
            emit("fund_roa_ttm_avg",calc(profitlib.get_return_on_assets,profit,avg_assets,positive_denominator=True))
            emit("fund_cash_roa_ttm_avg",calc(profitlib.get_cash_return_on_assets,ocf,avg_assets,positive_denominator=True))
            emit("fund_fcf_margin_ttm",calc(profitlib.get_free_cash_flow_margin,linear(ocf,capex,-1),rev,positive_denominator=True))
    if not events:
        raise RuntimeError("No calculable factors")
    result=pd.DataFrame(events).sort_values(["instrument","field","date","period"]).reset_index(drop=True)
    if result.duplicated(["instrument","date","period","field"]).any():
        raise ValueError("Duplicate financial PIT feature events")
    return result

"""Close-to-close, self-financing research simulator.

Uses QFQ relative returns for valuation and raw close for lot/cost estimates.
Not an exchange or corporate-action share ledger. No live trade functionality.
"""
from dataclasses import dataclass
import math
import numpy as np
import pandas as pd
from .portfolio import target_weights

def fee(notional,side,date,costs,multiplier=1.):
    if notional<=0:return dict(commission=0.,transfer=0.,stamp=0.,slippage=0.,fee=0.)
    rate=costs.pre_20230828_stamp_sell_rate if date<pd.Timestamp("2023-08-28") else costs.stamp_sell_rate
    result={"commission":max(costs.minimum_commission,notional*costs.commission_rate)*multiplier,
            "transfer":notional*costs.transfer_rate*multiplier,
            "stamp":notional*rate*multiplier if side=="SELL" else 0.,
            "slippage":notional*costs.slippage_rate*multiplier}
    return {**result,"fee":sum(result.values())}

def tradability(row,side,costs):
    price=row.get("close",np.nan)
    vals=np.array([row.get(x,np.nan) for x in ("open","high","low","close","volume")],dtype=float)
    if not np.isfinite(vals).all() or min(vals[:4])<=0 or vals[4]<=0 or vals[1]<max(vals[0],vals[3]) or vals[2]>min(vals[0],vals[3]):
        return "missing_or_suspended",0.
    explicit=row.get("limit_up" if side=="BUY" else "limit_down",np.nan)
    if pd.notna(explicit) and str(explicit).strip().lower() in {"true","1","1.0"}: return "explicit_price_limit",0.
    flat=max(vals[:4])-min(vals[:4])<=max(.01,price*1e-5)
    pct=row.get("change_pct",np.nan)
    if flat and pd.notna(pct) and (pct>0 if side=="BUY" else pct<0) and any(abs(abs(pct)-t)<=costs.lock_tolerance_pct for t in (5,10,20,30)):
        return "suspected_limit_lock",0.
    amount=row.get("amount",np.nan)
    if not np.isfinite(amount) or amount<=0: amount=vals[4]*price
    return None,float(amount)*costs.max_participation

def lot_down(notional,price,lot):
    if notional<=0:return 0.
    size=price*lot
    return math.floor((notional+1e-9)/size)*size

def buy_affordable(request,cash,price,lot,date,costs,multiplier):
    unit=price*lot
    hi=math.floor((min(request,cash)+1e-9)/unit)
    lo=0
    while lo<hi:
        mid=(lo+hi+1)//2; n=mid*unit
        if n+fee(n,"BUY",date,costs,multiplier)["fee"]<=cash+1e-8:lo=mid
        else:hi=mid-1
    return min(request,lo*unit)

@dataclass
class Backtest:
    daily: pd.DataFrame
    trades: pd.DataFrame
    holdings: pd.DataFrame
    attribution: pd.DataFrame

def backtest(market,scores,policy,start,end,costs,capital,min_cross_section,multiplier=1.,details=False):
    # Independent segments start in cash; no signal or outcome crosses split boundaries.
    cal=market.dates[(market.dates>=pd.Timestamp(start))&(market.dates<=pd.Timestamp(end))]
    if len(cal)<3: raise ValueError("Insufficient exchange sessions")
    wide=scores.unstack("instrument").reindex(index=cal,columns=market.symbols)
    adj=market.adjusted.reindex(cal)
    marks=market.adjusted.ffill().reindex(cal)
    raw={s:market.raw[s].reindex(cal) for s in market.symbols}
    if market.benchmark_close is not None:
        b=market.benchmark_close.reindex(cal)
        if b.isna().any() or (b<=0).any():raise ValueError("Benchmark not available across exact split dates")
        bench=b.pct_change(fill_method=None).fillna(0.)
    else:
        # Fixed supplied-universe daily equal-weight gross reference, not a tradable index.
        bench=marks.pct_change(fill_method=None).mean(axis=1).fillna(0.)
    cash=float(capital);pos={};daily=[];trades=[];holdings=[];attribution=[]
    last_mark={};prev_nav=float(capital);last_rebalance=None
    for i,date in enumerate(cal):
        gross_pnl=0.; missing=0;day_attr=[]
        for s,old in list(pos.items()):
            new_mark=adj.at[date,s]
            if pd.notna(new_mark) and new_mark>0:
                base=last_mark[s];new=old*float(new_mark/base)
                pnl=new-old;pos[s]=new;last_mark[s]=float(new_mark);gross_pnl+=pnl
                if details: day_attr.append({"date":date,"instrument":s,"gross_pnl":pnl,"fee":0.})
            else:missing+=1
        pre_nav=cash+sum(pos.values())
        assert np.isclose(pre_nav,prev_nav+gross_pnl,rtol=1e-11,atol=1e-6)
        day_fees=0.;notional_sum=0.;filled=0;blocked=0;partial=0
        signal_date=cal[i-1] if i else None
        closing=i==len(cal)-1
        due=bool(i and (last_rebalance is None or i-last_rebalance>=policy.rebalance_every))
        requested=None
        # Reserve the last session for liquidation. No new positions at the horizon end.
        if closing:requested={}
        elif due:
            requested=target_weights(wide.iloc[i-1],pos,policy,min_cross_section)
            if requested is not None:last_rebalance=i
        if requested is not None:
            target={s:pre_nav*w for s,w in requested.items()}
            def execute(s,side,wanted):
                nonlocal cash,day_fees,notional_sum,filled,blocked,partial
                row=raw[s].loc[date];reason,capacity=tradability(row,side,costs)
                if pd.isna(adj.at[date,s]) or adj.at[date,s]<=0:reason="missing_adjusted_quote"
                price=float(row.get("close",np.nan));before=pos.get(s,0.)
                actual=0.
                if reason is None:
                    desired=min(wanted,capacity)
                    if side=="SELL":
                        desired=min(desired,before)
                        # Complete liquidation may contain an odd-lot/notional-equivalent residual.
                        actual=before if desired>=before-1e-8 else lot_down(desired,price,costs.lot_size)
                        if actual>0 and fee(actual,side,date,costs,multiplier)["fee"]>cash+actual:actual=0.
                    else:
                        actual=buy_affordable(desired,cash,price,costs.lot_size,date,costs,multiplier)
                    if actual<=1e-8:reason="cash_liquidity_or_lot"
                f=fee(actual,side,date,costs,multiplier)
                status="BLOCKED"
                if actual>1e-8:
                    status="FILLED" if actual>=wanted-1e-6 else "PARTIAL"
                    if side=="SELL":
                        cash+=actual-f["fee"]; remaining=before-actual
                        if remaining>1e-8:pos[s]=remaining
                        else:pos.pop(s,None);last_mark.pop(s,None)
                    else:
                        cash-=actual+f["fee"];pos[s]=before+actual;last_mark[s]=float(adj.at[date,s])
                    day_fees+=f["fee"];notional_sum+=actual;filled+=1;partial+=status=="PARTIAL"
                    if details:day_attr.append({"date":date,"instrument":s,"gross_pnl":0.,"fee":f["fee"]})
                else:blocked+=1
                if cash< -1e-6:raise AssertionError("Negative cash; leverage forbidden")
                if details:trades.append({"date":date,"signal_date":None if closing else signal_date,"instrument":s,"side":side,
                    "status":status,"reason":reason or ("capacity_or_lot" if status=="PARTIAL" else None),
                    "requested_notional":wanted,"notional":actual,"raw_close":price,
                    "share_equivalent":actual/price if np.isfinite(price) and price>0 else np.nan,
                    **f})
            for s in sorted(list(pos)):
                delta=pos[s]-target.get(s,0.)
                if delta>1e-8:execute(s,"SELL",delta)
            for s in target:
                delta=target[s]-pos.get(s,0.)
                if delta>1e-8:execute(s,"BUY",delta)
        nav=cash+sum(pos.values())
        if not np.isfinite(nav) or nav<=0:raise ValueError("Nonpositive or invalid NAV")
        if not np.isclose(nav,prev_nav+gross_pnl-day_fees,rtol=1e-11,atol=1e-6):
            raise AssertionError("Cash/position/PnL reconciliation failed")
        if details:
            for s,value in pos.items():holdings.append({"date":date,"instrument":s,"value":value,"weight":value/nav})
            attribution.extend(day_attr)
        daily.append({"date":date,"signal_date":signal_date,"nav":nav,"cash":cash,"gross_pnl":gross_pnl,"fee":day_fees,
                      "net_return":nav/prev_nav-1,"gross_return":gross_pnl/prev_nav,"cost_return":day_fees/prev_nav,
                      "benchmark_return":float(bench.loc[date]),"turnover_two_way":notional_sum/pre_nav,
                      "holding_count":len(pos),"max_weight":max(pos.values(),default=0.)/nav,"missing_marks":missing,
                      "filled":filled,"partial":partial,"blocked":blocked,"cash_weight":cash/nav,
                      "score_count":int(wide.iloc[i-1].notna().sum()) if i else 0,
                      "rebalance":requested is not None})
        prev_nav=nav
    return Backtest(pd.DataFrame(daily),pd.DataFrame(trades,columns=["date","signal_date","instrument","side","status","reason","requested_notional","notional","raw_close","share_equivalent","commission","transfer","stamp","slippage","fee"]),
                    pd.DataFrame(holdings,columns=["date","instrument","value","weight"]),
                    pd.DataFrame(attribution,columns=["date","instrument","gross_pnl","fee"]))

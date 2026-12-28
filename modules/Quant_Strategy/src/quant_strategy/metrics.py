"""Performance, cost and uncertainty diagnostics."""
import numpy as np
import pandas as pd

def metrics(daily,capital,min_cross_section):
    r=daily["net_return"].to_numpy(float);b=daily["benchmark_return"].to_numpy(float)
    v=np.r_[capital,daily.nav.to_numpy(float)]
    total=v[-1]/capital-1
    benchmark=np.prod(1+b)-1
    dd=v/np.maximum.accumulate(v)-1
    n=len(r);vol=r.std(ddof=1) if n>1 else np.nan
    excess=r-b
    excess_vol=excess.std(ddof=1) if n>1 else np.nan
    eligible=daily.iloc[1:-1]
    coverage=(eligible.score_count>=min_cross_section).mean() if len(eligible) else 0.
    return {"days":n,"net_return":float(total),"benchmark_return":float(benchmark),
            "excess_return":float(total-benchmark),
            "annual_return":float((1+total)**(252/max(1,n))-1),
            "volatility":float(vol*np.sqrt(252)),
            "sharpe":float(r.mean()/vol*np.sqrt(252)) if vol>1e-12 else None,
            "information_ratio":float(excess.mean()/excess_vol*np.sqrt(252)) if excess_vol>1e-12 else None,
            "max_drawdown":float(dd.min()),"win_rate":float((r>0).mean()),
            "gross_pnl":float(daily.gross_pnl.sum()),"total_cost":float(daily.fee.sum()),
            "net_pnl":float(v[-1]-capital),"cost_pct_initial":float(daily.fee.sum()/capital),
            "annual_turnover_one_way":float(daily.turnover_two_way.mean()*252/2),
            "filled_orders":int(daily.filled.sum()),"partial_orders":int(daily.partial.sum()),
            "blocked_orders":int(daily.blocked.sum()),"missing_marks":int(daily.missing_marks.sum()),
            "score_coverage":float(coverage),"max_observed_weight":float(daily.max_weight.max()),
            "terminal_cash_weight":float(daily.cash_weight.iloc[-1]),"terminal_positions":int(daily.holding_count.iloc[-1])}

def passes(m,c,require_excess=True):
    reasons=[]
    if m["days"]<c.min_days:reasons.append("insufficient_days")
    if m["filled_orders"]<c.min_fills:reasons.append("insufficient_fills")
    if not m["net_return"]>0:reasons.append("nonpositive_net_return")
    if require_excess and c.require_benchmark_excess and not m["excess_return"]>0:reasons.append("nonpositive_benchmark_excess")
    if m["max_drawdown"]< -c.max_drawdown:reasons.append("drawdown_limit")
    if m["score_coverage"]<c.min_score_coverage:reasons.append("insufficient_score_coverage")
    if m["terminal_positions"]!=0:reasons.append("unliquidated_terminal_positions")
    return reasons

def block_bootstrap(daily,seed=42,block=10,reps=1000):
    """Descriptive moving-block interval for mean daily excess; not causal evidence."""
    excess=(daily.net_return-daily.benchmark_return).to_numpy(float)
    n=len(excess)
    if n<2*block:return None
    rng=np.random.default_rng(seed);starts=rng.integers(0,n-block+1,size=(reps,int(np.ceil(n/block))))
    indices=(starts[...,None]+np.arange(block)).reshape(reps,-1)[:,:n]
    estimates=excess[indices].mean(axis=1)*252
    low,high=np.quantile(estimates,[.025,.975])
    return {"seed":seed,"block_sessions":block,"resamples":reps,
            "annualized_mean_excess":float(excess.mean()*252),"95pct_low":float(low),"95pct_high":float(high),
            "warning":"Descriptive interval conditional on one selected strategy and this sample; not adjusted for all candidate searches."}

def month_report(daily):
    rows=[]
    for month,g in daily.groupby(daily.date.dt.to_period("M")):
        rows.append({"month":str(month),"net_return":(1+g.net_return).prod()-1,
                     "benchmark_return":(1+g.benchmark_return).prod()-1,
                     "gross_pnl":g.gross_pnl.sum(),"fees":g.fee.sum(),"turnover":g.turnover_two_way.sum(),
                     "filled":g.filled.sum(),"blocked":g.blocked.sum()})
    return pd.DataFrame(rows)

def regimes(daily):
    rows=[]
    for name,g in daily.groupby(np.where(daily.benchmark_return>=0,"benchmark_up_or_flat","benchmark_down")):
        rows.append({"regime":name,"sessions":len(g),"mean_net_return":g.net_return.mean(),
                     "mean_benchmark_return":g.benchmark_return.mean(),"mean_excess":(g.net_return-g.benchmark_return).mean()})
    return rows

from dataclasses import replace
from pathlib import Path
import json

import numpy as np
import pandas as pd
import pytest

from quant_strategy.config import Config,Costs,Criteria,Policy
from quant_strategy.data import Market,sha256,load_scores
from quant_strategy.engine import backtest,fee,tradability,buy_affordable
from quant_strategy.metrics import metrics,passes
from quant_strategy.portfolio import target_weights
from quant_strategy.research import run

SYMBOLS=["SH600000","SH600001","SH600002"]

def market_fixture(n=12):
    dates=pd.bdate_range("2025-01-02",periods=n)
    adj=pd.DataFrame({SYMBOLS[0]:10*1.02**np.arange(n),
                      SYMBOLS[1]:10*.99**np.arange(n),
                      SYMBOLS[2]:np.repeat(10.,n)},index=dates)
    raw={}
    for s in SYMBOLS:
        v=adj[s]
        raw[s]=pd.DataFrame({"open":v,"high":v*1.01,"low":v*.99,"close":v,
                            "volume":1e7,"amount":1e8,"change_pct":v.pct_change()*100},index=dates)
    return Market(dates,SYMBOLS,adj,raw,{},pd.Series(100.,index=dates))

def scores(market):
    idx=pd.MultiIndex.from_product([market.dates,market.symbols],names=["datetime","instrument"])
    return pd.Series(np.tile([3.,2.,1.],len(market.dates)),index=idx,name="model")

def test_portfolio_rules():
    s=pd.Series({"A":4.,"B":3.,"C":2.,"D":1.})
    result=target_weights(s,{"C":50},Policy("m",2,5,"equal",1,.4),3)
    assert result=={"A":.4,"C":.4}
    assert target_weights(s,{},Policy("m",2,min_score=5),3)=={}
    assert target_weights(s.iloc[:2],{},Policy("m",2),3) is None

def test_costs_and_lots():
    cost=Costs()
    d=pd.Timestamp("2025-01-02")
    assert fee(10000,"SELL",d,cost)["stamp"]==5.
    assert fee(10000,"BUY",d,cost)["stamp"]==0.
    assert fee(10000,"SELL",pd.Timestamp("2023-01-01"),cost)["stamp"]==10.
    bought=buy_affordable(10000,10000,10,100,d,cost,1.)
    assert bought==9000
    assert bought+fee(bought,"BUY",d,cost)["fee"]<=10000

def test_timing_cash_and_reconcile():
    m=market_fixture()
    result=backtest(m,scores(m),Policy("m",1,1),m.dates[0],m.dates[-1],Costs(),100000,3,details=True)
    buys=result.trades.loc[result.trades.side.eq("BUY") & result.trades.status.ne("BLOCKED")]
    assert buys.iloc[0].signal_date==m.dates[0]
    assert buys.iloc[0].date==m.dates[1]
    assert result.daily.gross_pnl.iloc[0]==0 and result.daily.gross_pnl.iloc[1]==0
    assert result.daily.gross_pnl.iloc[2]>0
    assert (result.daily.cash>=-1e-6).all()
    assert result.daily.holding_count.iloc[-1]==0
    assert result.daily.nav.iloc[-1]-100000==pytest.approx(result.daily.gross_pnl.sum()-result.daily.fee.sum())
    assert result.trades.fee.sum()==pytest.approx(result.daily.fee.sum())
    assert result.attribution.gross_pnl.sum()==pytest.approx(result.daily.gross_pnl.sum())
    assert result.attribution.fee.sum()==pytest.approx(result.daily.fee.sum())
    assert metrics(result.daily,100000,3)["net_return"]>0

def test_missing_mark_catches_up_and_locked_sell_not_free_capital():
    m=market_fixture(8)
    m.adjusted.loc[m.dates[2],SYMBOLS[0]]=np.nan
    m.raw[SYMBOLS[0]].loc[m.dates[2],:]=np.nan
    s=scores(m)
    s.loc[m.dates[1],SYMBOLS[0]]=0
    s.loc[m.dates[1],SYMBOLS[1]]=4
    result=backtest(m,s,Policy("m",1,1),m.dates[0],m.dates[-1],Costs(),100000,3,details=True)
    assert result.daily.loc[2,"missing_marks"]==1
    assert result.daily.loc[2,"gross_pnl"]==0
    assert result.daily.loc[3,"gross_pnl"]>0
    blocked=result.trades[(result.trades.date==m.dates[2])&(result.trades.status=="BLOCKED")]
    assert SYMBOLS[0] in blocked.instrument.tolist()
    assert (result.daily.cash>=-1e-6).all()

def test_conservative_lock():
    r=pd.Series({"open":11.,"high":11.,"low":11.,"close":11.,"volume":10000.,"change_pct":10.})
    assert tradability(r,"BUY",Costs())[0]=="suspected_limit_lock"
    assert tradability(r,"SELL",Costs())[0] is None

def make_run(where,invert_test=False,flat_validation=False):
    where.mkdir(); dates=pd.bdate_range("2025-01-02",periods=45)
    idx=pd.MultiIndex.from_product([dates,SYMBOLS],names=["datetime","instrument"])
    predictions=pd.DataFrame({"good":np.tile([3.,2.,1.],len(dates)),
                               "bad":np.tile([1.,2.,3.],len(dates))},index=idx)
    segments={"train":[str(dates[0].date()),str(dates[4].date())],
              "valid":[str(dates[5].date()),str(dates[24].date())],
              "test":[str(dates[25].date()),str(dates[-1].date())]}
    model=where/"model";model.mkdir()
    predictions.to_parquet(model/"predictions.parquet")
    predictions.loc[dates[25]:].to_parquet(model/"test_predictions.parquet")
    manifest={"artifact_type":"multifactor_model_run","schema_version":1,"run_id":"synthetic",
              "test_used_in_fit":False,"training_split":"train","preprocessing_fit_split":"train",
              "segments":segments,"model_parameters":{"good":{},"bad":{}},
              "label_expression":"Ref($close,-2)/Ref($close,-1)-1","label_offset":2,
              "checksums":{p.name:sha256(p) for p in model.iterdir()}}
    (model/"manifest.json").write_text(json.dumps(manifest))
    raw,qfq=where/"raw",where/"qfq";raw.mkdir();qfq.mkdir()
    for i,symbol in enumerate(SYMBOLS):
        # A wins, B is flat, C loses; only the held-out price path is modified.
        rate=[.02,0,-.02][i]
        if flat_validation:rate=0.
        ret=np.repeat(rate,len(dates))
        if invert_test:ret[25:]*=-1
        close=10*np.cumprod(1+ret)
        frame=pd.DataFrame({"trade_date":dates,"symbol":symbol[2:],"open":close,"close":close,
                            "high":close*1.01,"low":close*.99,"volume":1e7,"amount":1e8,"change_pct":ret*100})
        frame.assign(adjust="raw").to_parquet(raw/f"{symbol[2:]}.parquet",index=False)
        frame.assign(adjust="qfq").to_parquet(qfq/f"{symbol[2:]}.parquet",index=False)
    calendar=where/"day.txt";calendar.write_text("\n".join(d.strftime("%Y-%m-%d") for d in dates))
    bench=where/"benchmark.csv";pd.DataFrame({"date":dates,"close":100.}).to_csv(bench,index=False)
    return Config(model,raw,qfq,calendar,bench,initial_capital=100000,min_cross_section=3,
        top_ks=(1,),rebalance_intervals=(2,),weightings=("equal",),buffers=(0,),
        criteria=Criteria(min_days=10,min_fills=2,max_drawdown=.5,min_score_coverage=.5),
        data_version="synthetic")

def test_validation_freeze_holdout_and_ai_artifacts(tmp_path):
    a=make_run(tmp_path/"up")
    b=make_run(tmp_path/"down",invert_test=True)
    ea=run(a,tmp_path/"run_a");eb=run(b,tmp_path/"run_b")
    assert ea["selected_policy"]==eb["selected_policy"]
    assert ea["selected_policy"]["model"]=="good"
    assert ea["status"]=="HISTORICAL_RESEARCH_CANDIDATE"
    assert eb["status"]=="TEST_CRITERIA_FAILED"
    assert ea["test"]["net_return"]>0>eb["test"]["net_return"]
    assert (tmp_path/"run_a"/"strategy_candidate.json").exists()
    assert not (tmp_path/"run_b"/"strategy_candidate.json").exists()
    assert (tmp_path/"run_a"/"analysis_prompt.md").exists()
    assert (tmp_path/"run_a"/"test_selected"/"instrument_attribution.csv").exists()

def test_no_candidate_preserves_unseen_test_and_checksum(tmp_path):
    a=make_run(tmp_path/"flat",flat_validation=True)
    result=run(a,tmp_path/"run")
    assert result["status"]=="NO_VALIDATION_CANDIDATE"
    assert result["test_evaluated"] is False
    assert not (tmp_path/"run"/"test_selected").exists()
    with (a.model_run/"predictions.parquet").open("ab") as f:f.write(b"tamper")
    with pytest.raises(ValueError,match="checksum"):load_scores(a.model_run)

"""Validation-only policy selection, frozen test, and AI evidence bundle."""
from dataclasses import asdict
from datetime import datetime,timezone
from importlib.metadata import version
import hashlib
import json
from pathlib import Path
import tempfile
import os
import numpy as np
import pandas as pd
from .data import load_scores, load_market, sha256
from .engine import backtest
from .metrics import metrics,passes,block_bootstrap,month_report,regimes

def _pid(policy):
    return hashlib.sha256(json.dumps(asdict(policy),sort_keys=True).encode()).hexdigest()[:16]

def _save_details(root,name,result):
    sub=root/name;sub.mkdir()
    result.daily.to_csv(sub/"daily_returns.csv",index=False)
    result.trades.to_csv(sub/"trade_log.csv",index=False)
    result.holdings.to_parquet(sub/"daily_holdings.parquet",index=False)
    result.attribution.to_parquet(sub/"instrument_daily_attribution.parquet",index=False)
    if not result.attribution.empty:
        agg=result.attribution.groupby("instrument")[["gross_pnl","fee"]].sum()
        agg["net_pnl"]=agg.gross_pnl-agg.fee
        agg.to_csv(sub/"instrument_attribution.csv")
    month_report(result.daily).to_csv(sub/"monthly_returns.csv",index=False)

def _trusted_model_evidence(model_run,manifest,model):
    result={}
    for filename in ("feature_importance.csv","model_metrics.csv"):
        path=Path(model_run)/filename
        if not path.exists():continue
        if sha256(path)!=manifest["checksums"].get(filename):raise ValueError(f"Upstream checksum mismatch: {filename}")
        rows=pd.read_csv(path)
        rows=rows.loc[rows.model.eq(model)].replace([np.inf,-np.inf],np.nan)
        # Keep training/validation diagnostics separate from held-out diagnostics in the evidence.
        result[filename]=json.loads(rows.to_json(orient="records"))
    return result

def _safe(obj):
    # JSON must never silently emit non-standard NaN or Infinity.
    if isinstance(obj,dict):return {str(k):_safe(v) for k,v in obj.items()}
    if isinstance(obj,(list,tuple)):return [_safe(x) for x in obj]
    if isinstance(obj,Path):return str(obj)
    if isinstance(obj,(np.integer,)):return int(obj)
    if isinstance(obj,(float,np.floating)):return float(obj) if np.isfinite(obj) else None
    return obj

def write_json(path,obj):
    path.write_text(json.dumps(_safe(obj),ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")

PROMPT="""你是一位严谨的量化研究审稿人。根据本目录的 ai_evidence.json、验证期策略网格、冻结策略的逐日收益、交易、持仓、成本敏感性及分证券归因，分析本次实验。

1. 先检查数据来源、历史股票池、时间切分、预测信号 T → T+1 收盘执行、是否仅用验证期选择策略、测试期是否被冻结；指出任何样本偏差和执行近似。
2. 明确区分绝对净收益、基准收益、超额收益、交易费用、毛利润、样本量、波动率和回撤。不要把市场上涨当成选股 alpha。
3. 用月份、市场涨跌日、证券贡献、换手和费用压力场景判断收益集中度及脆弱性。若净亏损或没有候选策略，直说。
4. 基于上游因子重要性、IC/RankIC、模型参数，提出可证伪的收益机制假说。重要性、相关性和事后归因不是因果证明。指出哪些证据不足。
5. 提出下一轮独立样本的检验计划（行业/市值中性、点时股票池、交易限制、滑点/市场冲击、消融、滚动验证）。不要使用已经观察过的测试期反复优化策略。
6. 所有数值引用文件及具体字段；不编造缺失数据。区分已观察事实、解释性假说和未验证事项。不得承诺未来正收益或输出实盘交易指令。
"""

def run(config,output,progress=None):
    update=progress or (lambda *args:None)
    update(0,1,'Loading verified model predictions and market data')
    output=Path(output).resolve()
    if output.exists():raise FileExistsError(f"Output exists: {output}")
    scores,upstream,upstream_hash=load_scores(config.model_run)
    market=load_market(config,scores.index.get_level_values("instrument").unique())
    segments=upstream["segments"]
    # Selection function accesses validation scores only, never test outcomes.
    dates=scores.index.get_level_values("datetime")
    vs,ve=map(pd.Timestamp,segments["valid"])
    valid_scores=scores.loc[(dates>=vs)&(dates<=ve)]
    policies=config.grid(valid_scores.columns)
    if config.min_cross_section>len(market.symbols):raise ValueError("min_cross_section exceeds universe")
    if max(p.top_k for p in policies)>len(market.symbols):
        raise ValueError("Top-K exceeds supplied universe; set a smaller grid")
    rows=[];pool=[]
    update(0,len(policies),"Validation candidate comparison")
    def simulate(p,frame,split,multi=1.,details=False):
        return backtest(market,frame[p.model],p,*segments[split],config.costs,config.initial_capital,
                        config.min_cross_section,multiplier=multi,details=details)
    for i,p in enumerate(policies,1):
        result=simulate(p,valid_scores,"valid")
        m=metrics(result.daily,config.initial_capital,config.min_cross_section)
        reasons=passes(m,config.criteria)
        row={"policy_id":_pid(p),**asdict(p),**m,"validation_pass":not reasons,"rejection":";".join(reasons)}
        rows.append(row)
        if not reasons:pool.append((p,m,row))
        if i%10==0 or i==len(policies):
            print(f"Validation candidates {i}/{len(policies)}",flush=True)
            update(i,len(policies),"Validation candidate comparison")
    # Deterministic selection: validation Sharpe, net total return, then policy id.
    pool.sort(key=lambda x:(-(x[1]["sharpe"] if x[1]["sharpe"] is not None else -1e99),-x[1]["net_return"],_pid(x[0])))
    picked=None;stress_rows=[]
    update(len(policies),len(policies),"Validation stress and policy freeze")
    for p,m,row in pool:
        stress=simulate(p,valid_scores,"valid",config.criteria.stress_multiplier)
        stressed=metrics(stress.daily,config.initial_capital,config.min_cross_section)
        reasons=passes(stressed,config.criteria)
        stress_rows.append({"policy_id":_pid(p),"multiplier":config.criteria.stress_multiplier,**stressed,
                            "pass":not reasons,"rejection":";".join(reasons)})
        if not reasons:
            picked=(p,m,stressed);break
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".strategy-run-",dir=output.parent) as tmp:
        root=Path(tmp)
        pd.DataFrame(rows).to_csv(root/"validation_comparison.csv",index=False)
        pd.DataFrame(stress_rows,columns=["policy_id","multiplier","days","net_return","benchmark_return","excess_return",
            "annual_return","volatility","sharpe","information_ratio","max_drawdown","win_rate","gross_pnl","total_cost","net_pnl",
            "cost_pct_initial","annual_turnover_one_way","filled_orders","partial_orders","blocked_orders","missing_marks",
            "score_coverage","max_observed_weight","terminal_cash_weight","terminal_positions","pass","rejection"]).to_csv(root/"validation_cost_stress.csv",index=False)
        benchmark_kind="user_provided_index" if config.benchmark else "gross_equal_weight_supplied_universe_reference"
        evidence={"schema_version":1,"data_version":config.data_version,"sample_note":config.sample_note,
                  "upstream_run_id":upstream["run_id"],"upstream_manifest_sha256":upstream_hash,
                  "segments":segments,"benchmark_kind":benchmark_kind,"universe_size":len(market.symbols),
                  "symbols":market.symbols,"candidate_count":len(rows),"validation_baseline_pass_count":len(pool),
                  "validation_cost_stress_tested_count":len(stress_rows),
                  "validation_overview":{"positive_net_count":sum(r["net_return"]>0 for r in rows),
                    "positive_excess_count":sum(r["excess_return"]>0 for r in rows),
                    "highest_net_policy":max(rows,key=lambda r:r["net_return"]),
                    "rejection_counts":pd.Series([r["rejection"] or "eligible" for r in rows]).value_counts().to_dict()},
                  "selection_rule":"validation only: criteria, rank by net Sharpe then net return, first passing stressed costs",
                  "model_label_expression":upstream["label_expression"],"label_offset":upstream["label_offset"],
                  "timing":"T close signal; T+1 close execution; never buy on final session; liquidate at final close if tradable",
                  "costs":asdict(config.costs),"criteria":asdict(config.criteria),
                  "accounting":"QFQ mark-to-market values; raw price lot-equivalent sizing; no leverage; daily PnL/cash reconciles. Not an exchange-grade share ledger.",
                  "limitations":["No full order book/closing-auction liquidity, price-limit and lot rules approximated.",
                                 "Historical corporate-action adjusted marks and raw price sizing are not exact share accounting.",
                                 "Historical membership, delistings, industry and risk exposures require independent verification.",
                                 "Selection and historical positive returns do not guarantee future profitability.",
                                 "ML-backed features and factor importance are not causal evidence."],
                  "status":"NO_VALIDATION_CANDIDATE","test_evaluated":False}
        if picked:
            policy,val,val_stress=picked
            # Freeze the policy before reading any held-out outcomes.
            write_json(root/"frozen_policy.json",{"policy_id":_pid(policy),"policy":asdict(policy),
                       "selection_split":"valid","validation_metrics":val,"validation_stressed_metrics":val_stress})
            val_details=simulate(policy,valid_scores,"valid",details=True)
            _save_details(root,"validation_selected",val_details)
            ts,te=map(pd.Timestamp,segments["test"])
            test_scores=scores.loc[(dates>=ts)&(dates<=te)]
            update(len(policies),len(policies),"Frozen-policy held-out test and cost stress")
            held=simulate(policy,test_scores,"test",details=True)
            held_metrics=metrics(held.daily,config.initial_capital,config.min_cross_section)
            _save_details(root,"test_selected",held)
            test_stress=[]
            for scale in sorted(set([0.,1.,1.5,config.criteria.stress_multiplier])):
                res=held if scale==1 else simulate(policy,test_scores,"test",scale)
                test_stress.append({"multiplier":scale,**metrics(res.daily,config.initial_capital,config.min_cross_section)})
            pd.DataFrame(test_stress).to_csv(root/"test_cost_sensitivity.csv",index=False)
            stressed=next(m for m in test_stress if m["multiplier"]==config.criteria.stress_multiplier)
            issues=passes(held_metrics,config.criteria)+["stress:"+r for r in passes(stressed,config.criteria)]
            evidence.update({"status":"HISTORICAL_RESEARCH_CANDIDATE" if not issues else "TEST_CRITERIA_FAILED",
                "test_evaluated":True,"selected_policy":asdict(policy),"selected_policy_id":_pid(policy),
                "validation":val,"validation_stress":val_stress,"test":held_metrics,"test_cost_sensitivity":test_stress,
                "test_rejection":issues,"test_regime_diagnostics":regimes(held.daily),
                "test_block_bootstrap":block_bootstrap(held.daily),
                "upstream_model_evidence":_trusted_model_evidence(config.model_run,upstream,policy.model)})
            if not issues:
                write_json(root/"strategy_candidate.json",{"status":"HISTORICAL_RESEARCH_CANDIDATE",
                           "policy":asdict(policy),"validation":val,"test":held_metrics,
                           "stress_test":stressed,"not_live_trading":True,
                           "warning":"Passed specified historical tests; no guarantee of future returns."})
        write_json(root/"ai_evidence.json",evidence)
        (root/"analysis_prompt.md").write_text(PROMPT,encoding="utf-8")
        params=asdict(config)
        identity={"config":params,"upstream_manifest_sha256":upstream_hash,"market_sha256":market.hashes,
                  "software":{"quant_strategy":version("quant-strategy"),"numpy":version("numpy"),"pandas":version("pandas")},
                  "source_hashes":{p.name:sha256(p) for p in Path(__file__).parent.glob("*.py")}}
        run_id=hashlib.sha256(json.dumps(_safe(identity),sort_keys=True,allow_nan=False).encode()).hexdigest()
        checksums={str(p.relative_to(root)):sha256(p) for p in root.rglob("*") if p.is_file()}
        result={"run_id":run_id,"created_at":datetime.now(timezone.utc).isoformat(),"schema_version":1,
                **identity,"status":evidence["status"],"test_evaluated":evidence["test_evaluated"],"checksums":checksums}
        write_json(root/"manifest.json",result)
        os.rename(root,output)
    update(len(policies),len(policies),"Complete")
    return evidence

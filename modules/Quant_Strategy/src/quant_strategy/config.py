from dataclasses import dataclass,field
from itertools import product
from pathlib import Path
import json
import math

@dataclass(frozen=True)
class Costs:
    commission_rate: float=.0003
    minimum_commission: float=5.
    transfer_rate: float=.00001
    stamp_sell_rate: float=.0005
    pre_20230828_stamp_sell_rate: float=.001
    slippage_rate: float=.001
    lot_size: int=100
    max_participation: float=.05
    lock_tolerance_pct: float=.35

    def __post_init__(self):
        for key in ("commission_rate","minimum_commission","transfer_rate","stamp_sell_rate",
                    "pre_20230828_stamp_sell_rate","slippage_rate","lock_tolerance_pct"):
            val=getattr(self,key)
            if not math.isfinite(val) or val<0: raise ValueError(f"Invalid {key}")
        if not 0<self.max_participation<=1 or type(self.lot_size) is not int or self.lot_size<1:
            raise ValueError("Invalid participation or lot size")

@dataclass(frozen=True)
class Policy:
    model: str
    top_k: int=20
    rebalance_every: int=5
    weighting: str="equal"
    rank_buffer: int=0
    max_weight: float=1.
    min_score: float | None=None

    def __post_init__(self):
        if self.weighting not in {"equal","rank","positive_score"}: raise ValueError("Bad weighting")
        if any(type(x) is not int or x<1 for x in (self.top_k,self.rebalance_every)):
            raise ValueError("top_k and rebalance_every must be positive integers")
        if type(self.rank_buffer) is not int or self.rank_buffer<0 or not 0<self.max_weight<=1:
            raise ValueError("Bad rank buffer or position cap")
        if self.min_score is not None and not math.isfinite(self.min_score): raise ValueError("Bad min_score")

@dataclass(frozen=True)
class Criteria:
    min_days: int=60
    min_fills: int=10
    max_drawdown: float=.25
    require_benchmark_excess: bool=True
    stress_multiplier: float=2.
    min_score_coverage: float=.8

    def __post_init__(self):
        if self.min_days<2 or self.min_fills<1 or not 0<self.max_drawdown<=1:
            raise ValueError("Invalid criteria")
        if not math.isfinite(self.stress_multiplier) or self.stress_multiplier<1:
            raise ValueError("Stress multiplier must be >=1")
        if not 0<=self.min_score_coverage<=1: raise ValueError("Bad minimum score coverage")

@dataclass(frozen=True)
class Config:
    model_run: Path
    raw_dir: Path
    qfq_dir: Path
    calendar: Path
    benchmark: Path | None=None
    initial_capital: float=1_000_000.
    min_cross_section: int=5
    models: tuple[str,...]=()
    top_ks: tuple[int,...]=(5,10,20)
    rebalance_intervals: tuple[int,...]=(1,5,10)
    weightings: tuple[str,...]=("equal","rank")
    buffers: tuple[int,...]=(0,5)
    max_weight: float=1.
    min_scores: tuple[float|None,...]=(None,)
    costs: Costs=field(default_factory=Costs)
    criteria: Criteria=field(default_factory=Criteria)
    max_candidates: int=1024
    data_version: str="unspecified"
    sample_note: str="User-supplied research data; point-in-time universe not independently verified."

    def __post_init__(self):
        if not math.isfinite(self.initial_capital) or self.initial_capital<=0 or self.min_cross_section<3:
            raise ValueError("Invalid initial capital or min cross section")
        if not self.data_version.strip(): raise ValueError("data_version required")
        for seq in (self.top_ks,self.rebalance_intervals,self.weightings,self.buffers,self.min_scores):
            if not seq or len(set(seq))!=len(seq): raise ValueError("Grid values must be nonempty and unique")
        if self.models and len(set(self.models))!=len(self.models): raise ValueError("Duplicate models")
        for a,b,c,d,e in product(self.top_ks,self.rebalance_intervals,self.weightings,self.buffers,self.min_scores):
            Policy("check",a,b,c,d,self.max_weight,e)

    def grid(self,available):
        models=self.models or tuple(available)
        if set(models)-set(available): raise ValueError("Model not in verified prediction artifact")
        policies=[Policy(m,k,h,w,b,self.max_weight,s) for m,k,h,w,b,s in
                  product(models,self.top_ks,self.rebalance_intervals,self.weightings,self.buffers,self.min_scores)]
        if len(policies)>self.max_candidates: raise ValueError("Grid exceeds trial limit")
        return policies

def load(path):
    path=Path(path).resolve()
    raw=json.loads(path.read_text(encoding="utf-8"))
    for key in ("model_run","raw_dir","qfq_dir","calendar","benchmark"):
        if raw.get(key) is not None:
            p=Path(raw[key]).expanduser()
            raw[key]=p if p.is_absolute() else (path.parent/p).resolve()
    raw["costs"]=Costs(**raw.get("costs",{}))
    raw["criteria"]=Criteria(**raw.get("criteria",{}))
    return Config(**raw)

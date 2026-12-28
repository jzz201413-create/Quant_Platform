"""Deterministic long-only target weights and cost-conscious rank buffers."""
import numpy as np
import pandas as pd

def target_weights(scores:pd.Series,current,policy,min_cross_section):
    scores=scores.replace([np.inf,-np.inf],np.nan).dropna()
    if len(scores)<min_cross_section: return None
    ordered=sorted(scores.index,key=lambda s:(-float(scores[s]),str(s)))
    if policy.min_score is not None:
        ordered=[s for s in ordered if scores[s]>=policy.min_score]
    if not ordered: return {}
    retained=[s for s in ordered[:policy.top_k+policy.rank_buffer] if s in current][:policy.top_k]
    chosen=retained+[s for s in ordered if s not in retained][:max(0,policy.top_k-len(retained))]
    chosen=sorted(chosen,key=lambda s:(-float(scores[s]),str(s)))
    if not chosen: return {}
    if policy.weighting=="equal": weights=np.ones(len(chosen))
    elif policy.weighting=="rank": weights=np.arange(len(chosen),0,-1,dtype=float)
    else:
        weights=np.maximum(scores.loc[chosen].to_numpy(dtype=float),0)
        if weights.sum()<=0: return {}
    # Cap rather than redistributing blocked/concentrated capital into other securities.
    weights=np.minimum(weights/weights.sum(),policy.max_weight)
    return dict(zip(chosen,weights))

"""Audited, closed set of pure synthetic panel operators."""
import os
for env in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','BLIS_NUM_THREADS'):
    os.environ[env]='1'
import hashlib, json, math
import numpy as np


VERSION = '1.0'
OPS = {}
def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',',':'), allow_nan=False)

def sha(x):
    return hashlib.sha256(canon(x).encode()).hexdigest()

def register(key, fields, unit, window=20, bounds=(5,750), minimum='90%'):
    def bind(fn):
        OPS[key] = (fn, dict(algorithm_version=VERSION, fields=fields.split(), units=unit,
            window=window, bounds=list(bounds), minimum=minimum, params={}, dependencies=[], output='number|UNKNOWN'))
        return fn
    return bind

def unknown(reason):
    return dict(value=None,n=0,unknown_reason=reason,sample_hash=None)

def sample(x, mask, value, **extra):
    counts = mask.reshape(4,50).sum(1)
    n = int(mask.sum())
    if min(counts)<40 or n<160:
        return dict(unknown('INSUFFICIENT_COVERAGE'),n=n,cell_counts=counts.tolist())
    return dict(value=float(value()),n=n,sample_hash=sha([x.pool_hash,mask.tolist()]),
                unknown_reason=None,cell_counts=counts.tolist(),**extra)

@register('relative_amount','raw_amount trade_status is_st','ratio')
def relative(x,t,w):
    history=x.amount[t-w:t]
    ok=x.ok[t] & np.isfinite(history).all(0) & (x.ok[t-w:t].sum(0)>=math.ceil(.9*w))
    return sample(x,ok,lambda:x.amount[t,ok].sum()/history[:,ok].mean(0).sum())

@register('amihud_median','adj_close raw_amount trade_status is_st','abs_log_per_million')
def impact(x,t,w):
    a=x.impact[t-w:t]
    n=np.isfinite(a).sum(0)
    ok=x.ok[t] & (n>=math.ceil(.9*w))
    return sample(x,ok,lambda:np.median(np.nansum(a[:,ok],0)/n[ok]))

@register('turnover_median','turnover trade_status is_st','vendor_pct')
def turnover(x,t,w):
    ok=x.ok[t] & (x.ok[t-w:t].sum(0)>=math.ceil(.9*w))
    return sample(x,ok,lambda:np.median(np.nanmedian(x.turn[t-w:t,ok],axis=0)))

@register('trade_coverage','trade_status raw_amount adj_close is_st','share',5,(5,5),'200 statuses')
def coverage(x,t,w):
    return sample(x,x.known[t],lambda:x.ok[t].mean(),normal_count=int(x.ok[t].sum()))

def index_value(x,v):
    return dict(value=float(v),n=1,sample_hash=x.index_hash,unknown_reason=None)

@register('index_return','index_close','ratio_change',minimum='both endpoints')
def trend(x,t,w):
    return index_value(x,x.index[t]/x.index[t-w]-1)

@register('pool_breadth','adj_close trade_status is_st','share')
def breadth(x,t,w):
    hist=x.p[t-w:t]
    ok=x.ok[t] & (np.isfinite(hist).sum(0)>=math.ceil(.9*w))
    return sample(x,ok,lambda:np.mean(x.p[t,ok]>np.nanmean(hist[:,ok],0)))

@register('index_realized_vol','index_close','log_sd',minimum='complete')
def vol(x,t,w):
    return index_value(x,np.std(np.diff(np.log(x.index[t-w:t+1])),ddof=1))

@register('index_drawdown','index_close','fraction',60,minimum='complete')
def drawdown(x,t,w):
    return index_value(x,1-x.index[t]/max(x.index[t-w+1:t+1]))

def sectors(x,t,w,persist):
    windows=[x.ret[t-w+1:t+1]]
    if persist:
        if t<2*w: return unknown('WARMUP')
        windows.append(x.ret[t-2*w+1:t-w+1])
    masks=[np.isfinite(a).sum(0)>=math.ceil(.9*w) for a in windows]
    if not np.array_equal(masks[0],masks[-1]): return unknown('SAMPLE_CHANGE')
    mask=masks[0]
    groups=[x.sector==j for j in np.unique(x.sector) if j>=0]
    groups=[g&mask for g in groups if (g&mask).sum()>=max(5,.8*g.sum())]
    if len(groups)<8: return unknown('INDUSTRY_COVERAGE')
    common=np.logical_or.reduce(groups)
    vals=[]
    for a in windows:
        v=np.nansum(a,0)
        vals.append(np.array([v[g].mean()-v[common].mean() for g in groups]))
    if persist:
        ranks=[(v[:,None]>v).sum(1)+.5*(v[:,None]==v).sum(1) for v in vals]
        if any(np.ptp(r)==0 for r in ranks): return unknown('CONSTANT_RANK')
        return sample(x,common,lambda:np.corrcoef(*ranks)[0,1])
    return sample(x,common,lambda:np.diff(np.percentile(vals[0],[25,75]))[0])

@register('industry_relative_return_dispersion','adj_close industry trade_status is_st','log_iqr')
def dispersion(x,t,w):
    return sectors(x,t,w,False)

@register('industry_rank_persistence','adj_close industry trade_status is_st','spearman')
def persistence(x,t,w):
    return sectors(x,t,w,True)

def residuals(a,sector):
    out=np.empty_like(a)
    for g in np.unique(sector):
        mask=sector==g
        if g<0 or mask.sum()<6: raise ValueError('PEERS')
        b=a[:,mask]
        out[:,mask]=b-(b.sum(1,keepdims=True)-b)/(mask.sum()-1)
    return out

def absorption(c,k):
    d=np.diag(c)
    if not np.isfinite(c).all() or min(d)<=0: raise ValueError('COVARIANCE')
    r=c/np.sqrt(np.outer(d,d))
    eig=np.linalg.eigvalsh((r+r.T)/2)
    if min(eig)<-1e-8 or eig.sum()<=0: raise ValueError('SPECTRUM')
    return float(sum(eig[-k:])/eig.sum()),float(eig.sum())

@register('industry_residual_absorption','adj_close industry trade_status is_st','trace_share',20,(20,20),'21 complete prices, N=200')
def resonance(x,t,w):
    try:
        import sklearn
        from sklearn.covariance import LedoitWolf
    except ImportError: return unknown('SKLEARN_NOT_INSTALLED')
    a=x.ret[t-19:t+1]
    if a.shape!=(20,200) or not np.isfinite(a).all(): return unknown('FIXED_SAMPLE_REQUIRED')
    if min(a.std(0,ddof=1))<=1e-12: return unknown('ZERO_SD')
    try:
        z=residuals(a,x.sector)
        sd=z.std(0,ddof=1)
        if min(sd)<=1e-12: return unknown('ZERO_SD')
        z=(z-z.mean(0))/sd
        fit=LedoitWolf(assume_centered=False).fit(z)
        k=max(1,math.floor(.02*z.shape[1]))
        ar,tr=absorption(fit.covariance_,k)
        raw,_=absorption(np.corrcoef(z.T),k)
        return sample(x,np.ones(200,bool),lambda:ar,K=k,N=200,trace=tr,
                      shrinkage=float(fit.shrinkage_),sklearn=sklearn.__version__,diagnostic_unshrunk=raw)
    except (ValueError,np.linalg.LinAlgError) as err:
        return unknown(str(err))

for key,reason in [('actual_limit_up_share','LIMIT_AUDIT'),('actual_limit_down_share','LIMIT_AUDIT'),
                   ('gap_weak_close_share','CA_AND_LIMIT_AUDIT'),('high_turnover_stall_share','CA_AND_LIMIT_AUDIT'),
                   ('formation_tail_head_activity_gap','NOT_IMPLEMENTED'),('fixed_pool_amount_hhi','NOT_IMPLEMENTED'),
                   ('macro_expectations','EXPECTATION_SOURCE')]:
    register(key,reason,'unknown',20,(20,20),'NOT_IMPLEMENTED')(lambda x,t,w,r=reason:unknown(r))

REGISTRY={k:m for k,(_,m) in OPS.items()}
REG_HASH=sha(REGISTRY)

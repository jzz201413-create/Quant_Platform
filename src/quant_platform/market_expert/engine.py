"""Point-in-time summaries. Data admission is limited to the classroom recipe."""
from .registry import OPS, REGISTRY, VERSION, np, sha, unknown, math
from .schema import validate
from .fixture import open_fixture, MODE

def percentile(raw,t,length):
    x=raw(t)
    if t<length: return None,0,'INCOMPLETE_CALENDAR'
    if x['value'] is None: return None,0,x['unknown_reason']
    history=[raw(i) for i in range(t-length,t)]
    values=[v['value'] for v in history if v['value'] is not None and v['sample_hash']==x['sample_hash']]
    n=len(values)
    if n<math.ceil(length*5/6): return None,n,'INSUFFICIENT_REFERENCE'
    if min(values)==max(values): return None,n,'CONSTANT_REFERENCE'
    y=x['value']
    return (sum(v<y for v in values)+.5*values.count(y))/n,n,None

def summarize(x,m,t,gate,cache):
    op=m['registry_key']
    w=m['window']
    short,long=m['reference_short'],m['reference_long']
    denom=1 if op.startswith('index_') else 200
    def raw(j):
        key=op,w,j
        if key not in cache:
            cache[key]=OPS[op][0](x,j,w) if j>=w else unknown('WARMUP')
        a=cache[key]
        if a['value'] is not None and a['n']/denom<max(gate,m['coverage_gates']):
            return dict(unknown('INSUFFICIENT_COVERAGE'),n=a['n'])
        return a
    now=raw(t)
    old=raw(t-10)
    p,n,reason=percentile(raw,t,short)
    q,nl,why=percentile(raw,t,long)
    delta=dp=None
    if now['sample_hash'] and now['sample_hash']==old['sample_hash']:
        delta=now['value']-old['value']
        prev=percentile(raw,t-10,short)[0]
        if prev is not None and p is not None: dp=p-prev
    quality=min(now['n']/denom,n/short)
    standard={}
    if short==120: standard.update(percentile_120=p,delta10_p120=dp)
    if long==750: standard.update(percentile_750=q)
    return dict(now,**standard,metric_id=m['id'],registry_key=op,alias=m['alias'],unit=m['units'],
                algorithm_version=VERSION,education_id=m['education_id'],source_refs=m['source_refs'],
                denominator=denom,window=w,reference_short=short,reference_long=long,
                percentile_short=p,percentile_long=q,reference_count=n,long_count=nl,
                delta10_raw=delta,delta10_p_short=dp,quality=quality,direction=m['direction'],
                observability='OBSERVED' if now['value'] is not None else 'UNKNOWN',
                unknown_reason=reason,long_unknown=why,
                delta_unknown='SAMPLE_OR_REFERENCE' if dp is None else None)

def classify(a,rows):
    if any(r['percentile_short'] is None or r['quality']<a['quality'] for r in rows):
        return 'UNKNOWN',[]
    ps=[r['percentile_short'] if r['direction']==1 else 1-r['percentile_short'] for r in rows]
    def band(p): return 'LOW' if p<=a['lower'] else 'HIGH' if p>=a['upper'] else 'MID'
    flags=list(map(band,ps))
    low,high='LOW','HIGH'
    same=len(set(flags))==1
    opposed=low in flags and high in flags
    rule=a['rule']
    state='NO_EXTREME'
    if rule=='liquidity':
        if flags==[low,high]: state='LIQUIDITY_STRESS'
        elif flags==[high,low]: state='EASE'
        elif same and flags[0]!='MID': state='DIVERGENT'
    elif rule=='industry':
        state='SEPARATE'
    elif opposed: state='DIVERGENT'
    elif rule=='trend':
        u,v=rows[0]['value'],rows[1]['value']-.5
        if u*v<0: state='DIVERGENT'
        elif min(u,v)>0 and flags==[high,high]: state='STRONG_UP'
        elif max(u,v)<0 and flags==[low,low]: state='STRONG_DOWN'
    elif rule in ('risk','AND'):
        if same and flags[0]!='MID': state=flags[0]
    elif rule=='OR':
        if high in flags: state=high
        elif low in flags: state=low
    elif rule=='weighted':
        state=band(sum(w*p for w,p in zip(a['weights'],ps)))
    return state,flags

def propose_overlay(snapshot_hash,static_plan_hash,policy_hash):
    return dict(status='DISABLED',exposure_multiplier_or_null=None,reasons=['SYNTHETIC_ONLY'],execution_allowed=False)

def evaluate_state(manifest,profile):
    meta=validate(profile)
    x=open_fixture(manifest)
    t=len(x.index)-1
    cache={}
    specs={m['id']:m for m in profile['metrics']}
    rows={k:summarize(x,specs[k],t,profile['gates']['min_coverage'],cache) for k in meta['plan']}
    axes=[]
    for a in profile['axes']:
        if not a['enabled']: continue
        ms=[rows[k] for k in a['metric_refs']]
        state,flags=classify(a,ms)
        axes.append(dict(a,metrics=ms,status=state,flags=flags,disagreement=state=='DIVERGENT',
                         data_quality=min(m['quality'] for m in ms),limitations='QUALITY_IS_NOT_PROBABILITY'))
    used={k for a in axes for k in a['metric_refs']}
    gaps={k:r['unknown_reason'] for k,r in rows.items() if r['unknown_reason']}
    gaps.update({k:'UNKNOWN' for k in ('auction_volume','full_market_share','net_flow','actual_costs','real_positions')})
    bound=dict(manifest,profile_sha=meta['profile_hash'])
    card=dict(meta,mode=MODE,asof=manifest['asof'],input_sha=sha(manifest),manifest=bound,
              pool_hash=x.pool_hash,calendar_hash=manifest['calendar_hash'],axes=axes,
              optional=[r for k,r in rows.items() if k not in used],missing_evidence=gaps,
              sources=profile['sources'],education=profile['education'],hypotheses=profile['hypotheses'],
              overlay=propose_overlay(None,None,None),execution_allowed=False,not_investment_advice=True)
    card['observed_inputs']=dict(date=manifest['asof'][:10],index_close=float(x.index[-1]),
        raw_amount_total=float(x.amount[-1].sum()),normal_count=int(x.ok[-1].sum()),field_units='CNY, index points')
    return dict(card,snapshot_hash=sha(card))

def changed(x,y,path=''):
    if x==y: return []
    if type(x)==type(y)==dict and x.keys()==y.keys():
        return [d for k in sorted(x) for d in changed(x[k],y[k],path+'/'+k)]
    if type(x)==type(y)==list and len(x)==len(y):
        return [d for i,(a,b) in enumerate(zip(x,y)) for d in changed(a,b,path+'/'+str(i))]
    return [dict(path=path,before=x,after=y)]

def compare(m,p,q):
    a,b=evaluate_state(m,p),evaluate_state(m,q)
    def summary(card):
        return [{k:row[k] for k in ('id','status','flags','data_quality','disagreement','lower','upper')} for row in card['axes']]
    return dict(mode=MODE,differences=dict(old_profile_sha=a['profile_hash'],new_profile_sha=b['profile_hash'],
        same_input_sha=a['input_sha'],registry_hash=a['registry_hash'],snapshots=[a['snapshot_hash'],b['snapshot_hash']],
        changed_params=changed(p,q),before_axes=summary(a),after_axes=summary(b),
        reason='同一份合成输入，按两套配置分别判定。分位不超过下界为低，达到上界为高，极端冲突单列。',
        observed_risk_exposure_change='DISABLED',observed_cost_proxy_change_or_unknown='UNKNOWN',
        assumptions=['教学假设每一万元单边计费基数，费率从万三到万六，费用从3元到6元。无实际数量和费率，未计法定税。','阈值提高可能增加误报，降低可能漏报。'],
        what_did_not_change=['SYNTHETIC_X','REGISTRY','NO_EXECUTION'],not_advice=True))

def render(card,lang='zh'):
    zh=lang=='zh'
    ed={e['id']:e for e in card['education']}
    lines=[('合成课堂 | 状态质量不是收益概率 | 非投资建议，非本人、非背书' if zh else
            'Synthetic lesson | Quality is not probability | No advice or endorsement'),
           card['asof']+'  SHA256 '+card['snapshot_hash']]
    lines.append(('当日原始输入  ' if zh else 'Observed input  ')+str(card['observed_inputs']))
    for a in card['axes']:
        lines.append(f"\n{a['id']} {a['alias']}  {a['status']}  Q={a['data_quality']:.3f}  [{a['lower']}, {a['upper']}]")
        for r in a['metrics']:
            lines.append(f"  {r['alias']} = {r['value']} {r['unit']} | n={r['n']}/{r['denominator']} | p{r['reference_short']}={r['percentile_short']} ({r['reference_count']}) | p{r['reference_long']}={r['percentile_long']} | Δ10={r['delta10_raw']} | {r['unknown_reason'] or ''} {r['long_unknown'] or ''}".replace('None','UNKNOWN'))
            if 'K' in r: lines.append(f"  N={r['N']} K={r['K']} shrinkage={r['shrinkage']:.5f} diagnostic={r['diagnostic_unshrunk']:.5f}")
        e=ed[a['education_id']]
        lines.append(e['plain_language'].get(lang,e['plain_language']['zh']))
        if zh:
            lines.extend(['可能机制（未检验）  '+e['theory']+'。'+e['why_it_matters'],
                          '前提  '+' / '.join(e['assumptions']),'替代解释  '+' / '.join(e['alternative_explanations']),
                          '反例  '+' / '.join(e['counterexamples']),'失效条件  '+' / '.join(e['failure_conditions']),
                          '来源  '+','.join(e['source_citations'])])
            for i in e['parameter_explanations']:
                lines.append(f"  {i['name']} 默认 {i['default']} 范围 [{i['allowed_min']}, {i['allowed_max']}] {i['change_expected_semantics']}。{i['known_cost_or_risk_tradeoff']}")
    lines.append('\n'+('辅助观测' if zh else 'Diagnostics'))
    for r in card['optional']:
        lines.append(f"{r['alias']}  {r['value'] if r['value'] is not None else 'UNKNOWN'}  {r['unknown_reason'] or ''}")
    lines.extend(['UNKNOWN  '+str(card['missing_evidence']),
                  'DISABLED  '+('没有真实成本、竞价量或持仓证据，不做交易或预测。' if zh else 'No execution or predictions.')])
    return '\n'.join(lines+[s['id']+' '+s['url'] for s in card['sources']])

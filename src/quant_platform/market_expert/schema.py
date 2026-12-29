"""Versioned, closed JSON vocabulary. Only project-local files may be read."""
from pathlib import Path
import re, datetime, math
from .registry import REGISTRY, REG_HASH, VERSION, sha, canon, json

ROOT=Path(__file__).resolve().parent
SCHEMA='1.0'
class Reject(ValueError):
    def __init__(self,code,path='',reason=''):
        self.detail=dict(error=code,path=path,reason=reason or code,retryable=False)
        super().__init__(code+' '+path)

def check(ok,code='PROFILE_SCHEMA_INVALID',path='',reason=''):
    if not ok: raise Reject(code,path,reason)

def local(path):
    s=str(path)
    check(not s.startswith(('//','\\\\')) and '..' not in Path(s).parts and
          ':' not in s[2:] and not re.match('^[a-zA-Z]+://',s),'UNSAFE_CONFIG','path')
    p=Path(s).resolve()
    check(ROOT in p.parents,'UNSAFE_CONFIG','path')
    return p

def pairs(seq):
    check(len(seq)==len(dict(seq)),'DUPLICATE_ID','JSON key')
    return dict(seq)

def tree(x,depth=0,field=None):
    check(depth<16,'UNSAFE_CONFIG','depth')
    if isinstance(x,dict):
        for k,v in x.items():
            check(len(k)<100,'UNSAFE_CONFIG','key')
            tree(v,depth+1,k)
    if isinstance(x,list):
        for v in x: tree(v,depth+1)
    if type(x) in (int,float): check(abs(x)<1e15,'PARAM_OUT_OF_RANGE','number')
    if isinstance(x,str):
        check((field=='url' or '://' not in x) and len(x)<=1000 and
              not re.search(r'[\x00-\x1f\x7f\ud800-\udfff]|(?:\b(?:exec|eval|import|compile|subprocess|powershell|os\.system|curl|bash|python|shell|javascript)\b|__|\.\.[/\\]|[;$' + chr(96) + r'{}\\]|^[A-Za-z]:/|^/)',x,re.I),
              'UNSAFE_CONFIG','text')

def read(path):
    p=local(path)
    check(p.suffix=='.json' and p.is_file() and p.stat().st_size<=512000,'UNSAFE_CONFIG','file')
    try: x=json.loads(p.read_text(encoding='utf-8'),object_pairs_hook=pairs)
    except (json.JSONDecodeError,RecursionError,UnicodeError) as e: raise Reject('UNSAFE_CONFIG','JSON',str(e))
    tree(x)
    return x

def obj(**fields):
    return dict(type='object',properties=fields,required=list(fields),additionalProperties=False)
def arr(item,n=1):
    return dict(type='array',items=item,minItems=n,maxItems=80)
def num(lo,hi,t='number'):
    return dict(type=t,minimum=lo,maximum=hi)
def enum(*args): return dict(enum=list(args))
def const(x): return dict(const=x)
S=dict(type='string',minLength=1,maxLength=1000)
ID=dict(type='string',pattern='^[A-Za-z][A-Za-z0-9_-]{0,47}$')
B=dict(type='boolean')
Q=num(.8,1)
P=num(0,1)
W=num(5,750,'integer')
REF=arr(ID)
SRC=obj(id=ID,url=dict(type='string',pattern=r'^https://[a-zA-Z0-9.-]+\.[A-Za-z]{2,}/[A-Za-z0-9._~/%?=&-]+$'),
        publication=S,publication_date_or_unknown=S,retrieved_at=S,access_scope=S)
HYP=obj(id=ID,claim_summary=S,source_refs=REF,inference=S,testable_hypothesis=S,
        observable_inputs=REF,unobservable_gap=S,proposed_direction_or_null=enum(None,'positive','negative'),
        falsification_or_uncertainty_rule=S,education_id=ID)
PARAM=obj(name=ID,unit=S,meaning=S,default=num(0,750),allowed_min=num(0,750),allowed_max=num(0,750),
          change_expected_semantics=S,known_cost_or_risk_tradeoff=S,limitations=S)
LANG=obj(zh=S,en=S)
LANG['required']=['zh']
EDU=obj(id=ID,plain_language=LANG,theory=S,why_it_matters=S,assumptions=arr(S),
        alternative_explanations=arr(S),failure_conditions=arr(S),counterexamples=arr(S),
        source_citations=REF,fact_vs_inference=dict(arr(S),minItems=5),
        parameter_explanations=arr(PARAM),not_investment_advice=const(True))
MET=obj(id=ID,registry_key=enum(*REGISTRY),algorithm_version=const(VERSION),alias=S,params=obj(),
        window=W,reference_short=W,reference_long=W,direction=enum(1,-1),units=S,dependencies=arr(ID,0),
        missing_policy=const('UNKNOWN'),coverage_gates=Q,source_refs=REF,education_id=ID)
RULES={'liquidity':['relative_amount','amihud_median'],'trend':['index_return','pool_breadth'],
       'risk':['index_realized_vol','index_drawdown'],'industry':['industry_relative_return_dispersion','industry_rank_persistence']}
AX=obj(id=ID,alias=S,metric_refs=REF,rule=enum(*RULES,'AND','OR','weighted'),enabled=B,lower=P,upper=P,
       weights=arr(P),quality=Q,conflict=const('DIVERGENT'),education_id=ID)
PROFILE=obj(schema_version=const(SCHEMA),profile_id=ID,profile_version=dict(type='string',pattern=r'^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$'),
            title=S,description=S,author_meta=S,non_endorsement=const(True),hypotheses=arr(HYP),sources=arr(SRC),
            metrics=arr(MET),axes=arr(AX),gates=obj(mode=const('SYNTHETIC_ONLY'),min_coverage=Q),
            risk_overlay=obj(enabled=const(False),bounded_multiplier=num(.5,1),max_factor_deviation=num(0,.2),missing_policy=const('ABSTAIN')),
            validation=obj(status=enum('UNTESTED','SYNTHETIC_TESTED','FUTURE_PROTOCOL_FROZEN'),independent_sample=const(False),
                           primary_endpoint=S,comparison=S,coverage_threshold=Q,cost_rules=S,limitations=S),
            provenance=S,education=arr(EDU))
PROFILE['$schema']='https://json-schema.org/draft/2020-12/schema'

def shape(x,s,path='profile'):
    err='EDUCATION_INCOMPLETE' if 'education' in path else 'SOURCE_NOT_VERIFIED' if 'source' in path else 'PROFILE_SCHEMA_INVALID'
    if 'const' in s: check(x==s['const'] and type(x)==type(s['const']),err,path)
    elif 'enum' in s:
        check(any(type(x)==type(y) and x==y for y in s['enum']),'UNKNOWN_OPERATOR' if path.endswith('registry_key') else err,path)
    elif s['type']=='object':
        check(type(x)==dict,err,path)
        for k in s['required']:
            check(k in x,'EDUCATION_INCOMPLETE' if 'education' in k else 'SOURCE_NOT_VERIFIED' if 'source' in k else err,path+'.'+k)
        for k,v in x.items():
            check(k in s['properties'],err,path+'.'+k,'unknown key')
            shape(v,s['properties'][k],path+'.'+k)
    elif s['type']=='array':
        check(type(x)==list and s['minItems']<=len(x)<=s['maxItems'],err,path)
        for i,v in enumerate(x): shape(v,s['items'],f'{path}[{i}]')
    elif s['type']=='string':
        check(type(x)==str and bool(x.strip()) and re.fullmatch(s.get('pattern','.+'),x),err,path)
    elif s['type']=='boolean': check(type(x)==bool,err,path)
    else:
        check(type(x) in ((int,) if s['type']=='integer' else (int,float)) and s['minimum']<=x<=s['maximum'],'PARAM_OUT_OF_RANGE',path)

def validate(p):
    check(type(p)==dict and p.get('schema_version')==SCHEMA,'UNSUPPORTED_SCHEMA_VERSION','schema_version')
    tree(p)
    shape(p,PROFILE)
    groups={}
    for key in ('sources','hypotheses','metrics','axes','education'):
        groups[key]={row['id']:row for row in p[key]}
        check(len(groups[key])==len(p[key]),'DUPLICATE_ID',key)
    for s in p['sources']:
        try:
            dt=datetime.datetime.fromisoformat(s['retrieved_at'])
            check(dt.tzinfo is not None,'SOURCE_NOT_VERIFIED',s['id'])
            if s['publication_date_or_unknown']!='UNKNOWN':
                check(datetime.date.fromisoformat(s['publication_date_or_unknown'])<=dt.date(),'SOURCE_NOT_VERIFIED',s['id'])
        except ValueError: raise Reject('SOURCE_NOT_VERIFIED',s['id'])
    for k in ('metrics','hypotheses','axes','education'):
        for r in p[k]:
            check(r.get('education_id',p['education'][0]['id']) in groups['education'],'EDUCATION_INCOMPLETE',r['id'])
            check(set(r.get('source_refs',r.get('source_citations',[])))<=groups['sources'].keys(),'SOURCE_NOT_VERIFIED',r['id'])
    for e in p['education']:
        for v in e['parameter_explanations']:
            check(v['allowed_min']<=v['default']<=v['allowed_max'],'EDUCATION_INCOMPLETE',e['id'])
    metrics=groups['metrics']
    for h in p['hypotheses']:
        check(set(h['observable_inputs'])<=metrics.keys(),path=h['id'])
    plan=[]
    def visit(k,stack):
        check(k not in stack,'DEPENDENCY_CYCLE',k)
        check(k in metrics,path=k)
        if k in plan: return
        for d in metrics[k]['dependencies']: visit(d,stack+[k])
        plan.append(k)
    for k in metrics: visit(k,[])
    for k,m in metrics.items():
        info=REGISTRY[m['registry_key']]
        a,b=info['bounds']
        check(a<=m['window']<=b and m['reference_short']<m['reference_long'],'PARAM_OUT_OF_RANGE',k+'.window')
        check(m['units']==info['units'] and m['dependencies']==info['dependencies'],path=k+'.contract')
    for a in p['axes']:
        ids=a['metric_refs']
        check(len(set(ids))==len(ids) and set(ids)<=metrics.keys(),path=a['id'])
        check(a['lower']<a['upper'] and len(a['weights'])==len(ids) and abs(sum(a['weights'])-1)<1e-10,'PARAM_OUT_OF_RANGE',a['id'])
        if a['rule'] in RULES:
            check([metrics[i]['registry_key'] for i in ids]==RULES[a['rule']] and
                  all(metrics[i]['direction']==1 for i in ids) and a['weights']==[.5,.5],path=a['id']+'.template')
        elif a['rule']!='weighted':
            check(all(abs(i-1/len(ids))<1e-10 for i in a['weights']),path=a['id']+'.weights')
    check(any(a['enabled'] for a in p['axes']),path='axes.enabled')
    return dict(schema_version=SCHEMA,profile_hash=sha(p),registry_hash=REG_HASH,registry_version=VERSION,
                source_hash=sha(p['sources']),plan=plan,plan_hash=sha([plan,p,REG_HASH]),
                observability={k:('UNKNOWN' if REGISTRY[m['registry_key']]['minimum']=='NOT_IMPLEMENTED' else 'SYNTHETIC_ONLY') for k,m in metrics.items()},
                non_endorsement=True,real_allowed=False)

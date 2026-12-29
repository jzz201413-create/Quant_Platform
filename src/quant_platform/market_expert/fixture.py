"""Only named deterministic recipes cross the CLI boundary. No market file reader."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from .schema import SCHEMA, check, Reject
from .registry import REG_HASH, sha, np

MODE='SYNTHETIC_ONLY'
NAME='SYN_CLASSROOM_V1'
FORMATION='2030-01-01'
FIELDS={'date','available_at','adj_close','raw_amount','turnover','trade_status','is_st'}

def generate(days=201):
    check(type(days)==int and 61<=days<=900,'PARAM_OUT_OF_RANGE','days')
    pool=[dict(code=f'SYN_{j:03}',cell=j//50,industry=j%10) for j in range(200)]
    calendar=[]
    d=date.fromisoformat(FORMATION)
    while len(calendar)<days:
        d+=timedelta(days=1)
        if d.weekday()<5: calendar.append(str(d))
    # Separate streams preserve every prefix when days are appended.
    normal=lambda seed:np.random.default_rng(seed).standard_normal((days,200))
    log=.01*normal(1)+.005*normal(2)[:,np.arange(200)%10]+.003*normal(3)[:,0:1]
    prices=np.round(30*np.exp(log.cumsum(0)),6)
    amounts=np.rint(1e7*np.exp(.2*normal(4)+.28*normal(5)[:,:1]))
    amounts[200:201]*=.65
    turns=np.round(np.exp(.2*normal(6)),5)
    idx=np.round(1000*np.exp((.01*normal(7)[:,0]).cumsum()),6)
    daily=[]
    index=[]
    for i,day in enumerate(calendar):
        stamp=day+'T16:00:00+08:00'
        daily.append(dict(date=day,available_at=stamp,adj_close=prices[i].tolist(),
            raw_amount=amounts[i].tolist(),turnover=turns[i].tolist(),trade_status=['NORMAL']*200,is_st=[False]*200))
        index.append(dict(date=day,available_at=stamp,index_close=float(idx[i])))
    return pool,calendar,daily,index

def manifest(days=201):
    pool,cal,daily,index=generate(days)
    return dict(schema_version=SCHEMA,mode=MODE,fixture=NAME,days=days,asof=cal[-1]+'T17:00:00+08:00',
        formation_date=FORMATION,formation_available_at=FORMATION+'T16:00:00+08:00',pool_hash=sha(pool),
        calendar_hash=sha(cal),industry_snapshot_hash=sha([r['industry'] for r in pool]),
        license_audit_hash=sha('SYNTHETIC_ONLY'),availability_hash=sha([r['available_at'] for r in daily]),
        adjustment='SYN_QFQ',action_audit_hash=None,limit_audit_hash=None,registry_hash=REG_HASH,
        profile_sha='BIND_AT_EVALUATION',data_sha=sha([daily,index]))

def timestamp(s):
    try:
        t=datetime.fromisoformat(s)
        check(t.utcoffset()==timedelta(hours=8) and t.isoformat()==s,'TIME_LEAKAGE',str(s))
        return t
    except (TypeError,ValueError): raise Reject('TIME_LEAKAGE','timestamp')

def panel(pool,cal,daily,index,asof):
    check(len(pool)==200 and len({r['code'] for r in pool})==200 and
          all(r['cell']==i//50 and r['code']==f'SYN_{i:03}' for i,r in enumerate(pool)),'UNKNOWN_DATA','pool')
    check(cal==sorted(set(cal)) and len(daily)==len(index)==len(cal),'UNKNOWN_DATA','calendar')
    end=timestamp(asof)
    for rows,fields in ((daily,FIELDS),(index,{'date','available_at','index_close'})):
        for i,row in enumerate(rows):
            check(set(row)==fields,'UNKNOWN_DATA','fields')
            t=timestamp(row['available_at'])
            check(row['date']<=asof[:10] and timestamp(row['date']+'T15:00:00+08:00')<t<=end,'TIME_LEAKAGE',row['date'])
            check(row['date']==cal[i],'UNKNOWN_DATA','date order')
    def matrix(field):
        values=[r[field] for r in daily]
        check(all(type(v)==list and len(v)==200 for v in values),'UNKNOWN_DATA',field)
        return np.array(values)
    def numeric(a):
        check(a.dtype.kind in 'fiu' and np.isfinite(a).all(),'UNKNOWN_DATA','nonfinite')
        return a.astype(float)
    idx=numeric(np.array([r['index_close'] for r in index]))
    p,amount,turn=[numeric(matrix(k)) for k in ('adj_close','raw_amount','turnover')]
    status=matrix('trade_status')
    st=matrix('is_st')
    check(st.dtype.kind=='b' and np.isin(status,['NORMAL','SYN_AUDITED_HALT','UNKNOWN']).all(),'UNKNOWN_DATA','status')
    known=status!='UNKNOWN'
    normal=status=='NORMAL'
    check((idx>0).all() and (p>0).all() and (amount[normal]>0).all() and (turn>=0).all() and
          (amount[status=='SYN_AUDITED_HALT']==0).all(),'UNKNOWN_DATA','price or amount')
    ok=normal & ~st
    amount[~known | st]=np.nan
    p[~ok]=turn[~ok]=np.nan
    ret=np.diff(np.log(p),axis=0,prepend=np.nan)
    impact=np.abs(ret)/(np.where(ok,amount,np.nan)/1e6)
    return SimpleNamespace(p=p,ret=ret,amount=amount,turn=turn,index=idx,known=known,ok=ok,impact=impact,
        sector=np.array([r['industry'] for r in pool]),pool_hash=sha(pool),index_hash=sha('SYN_INDEX'))

def open_fixture(m):
    check(type(m)==dict and m.get('mode')==MODE,'REAL_DISABLED','mode')
    check(m.get('fixture')==NAME,'UNKNOWN_DATA','fixture')
    expected=manifest(m.get('days'))
    check(m.get('asof')==expected['asof'] and m.get('formation_available_at')==expected['formation_available_at'],'TIME_LEAKAGE','asof')
    check(sha(m)==sha(expected),'UNKNOWN_DATA','manifest','only the exact synthetic recipe is accepted')
    pool,cal,daily,index=generate(m['days'])
    return panel(pool,cal,daily,index,m['asof'])

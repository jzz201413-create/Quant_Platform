"""Independent synthetic from-cash expert constraint sandbox. No side effects."""
import json,re
from decimal import Decimal,localcontext
MAX_BODY=131072
MAX_NAV=Decimal("1000000000000")
MAX_ITEMS=200
ID_RE=re.compile(r"SYN_[A-Za-z0-9_-]{1,48}\Z")
NUM_RE=re.compile(r"(?:0|[1-9][0-9]{0,12})(?:\.[0-9]{1,12})?\Z")
CAP_STATUSES={"KNOWN","UNKNOWN","HALT"}
class SandboxError(ValueError):
    def __init__(self,code,path):
        self.status=422
        self.detail={"error":code,"path":path,"retryable":False}
        super().__init__(code+":"+path)
def require(cond,code,path):
    if not cond:raise SandboxError(code,path)
def keys(obj,expected,path,optional=()):
    require(type(obj) is dict and set(expected)<=set(obj)<=set(expected)|set(optional),"INVALID_FIELDS",path)
def identifier(x,path):
    require(type(x) is str and ID_RE.fullmatch(x) is not None,"SYNTHETIC_ID_REQUIRED",path)
    return x
def number(x,path,limit=MAX_NAV):
    require(type(x) in (str,int,Decimal),"INVALID_NUMBER",path)
    s=str(x)
    require(len(s)<=27 and NUM_RE.fullmatch(s) is not None,"INVALID_NUMBER",path)
    d=Decimal(s)
    require(d.is_finite() and 0<=d<=limit,"OUT_OF_RANGE",path)
    return d
def cents(x):
    return int(x*100)
def money(n):
    return str(n//100)+"."+str(n%100).zfill(2)
def fraction_field(obj,name,path):
    keys(obj,(name,"evidence_id"),path)
    identifier(obj["evidence_id"],path+".evidence_id")
    return None if obj[name] is None else number(obj[name],path+"."+name,Decimal(1))
def validate(payload):
    keys(payload,("mode","intent","nav","positions","risk","liquidity"),"body",("enabled",))
    require(payload["mode"]=="SYNTHETIC_ONLY","REAL_DISABLED","mode")
    require(payload["intent"]=="FROM_CASH","NOT_SUPPORTED","intent")
    enabled=payload.get("enabled",False)
    require(type(enabled) is bool,"INVALID_ENABLED","enabled")
    nav=number(payload["nav"],"nav")
    require(nav>=Decimal(".01") and nav*100==int(nav*100),"NAV_CENTS_REQUIRED","nav")
    risk=fraction_field(payload["risk"],"gross_cap","risk")
    liq=fraction_field(payload["liquidity"],"turnover_budget_fraction","liquidity")
    items=payload["positions"]
    require(type(items) is list and 1<=len(items)<=MAX_ITEMS,"POSITION_LIMIT","positions")
    rows=[]
    for i,x in enumerate(items):
        path=f"positions.{i}"
        keys(x,("id","weight","capacity_status","capacity","evidence_id"),path)
        iid=identifier(x["id"],path+".id")
        evidence=identifier(x["evidence_id"],path+".evidence_id")
        w=number(x["weight"],path+".weight",Decimal(1))
        status=x["capacity_status"]
        require(type(status) is str and status in CAP_STATUSES,"INVALID_CAPACITY_STATUS",path)
        if status=="UNKNOWN":
            require(x["capacity"] is None,"UNKNOWN_MUST_BE_NULL",path)
            cap=None
        else:
            cap=number(x["capacity"],path+".capacity")
            require(status!="HALT" or cap==0,"HALT_MUST_BE_ZERO",path)
        rows.append((iid,w,status,cap,evidence))
    require(len({x[0] for x in rows})==len(rows),"DUPLICATE_ID","positions")
    require(sum(x[1] for x in rows)<=1,"WEIGHT_SUM","positions")
    return enabled,nav,risk,liq,sorted(rows,key=lambda x:x[0])
def evaluate(payload):
    with localcontext() as ctx:
        ctx.prec=50
        enabled,nav,risk,liq,rows=validate(payload)
        nav_c=cents(nav)
        off=[dict(id=iid,amount=money(cents(nav*w)),weight=str(w)) for iid,w,_,_,_ in rows]
        off_total=sum(cents(nav*w) for _,w,_,_,_ in rows)
        result=dict(scope="SYNTHETIC_ONLY",intent="FROM_CASH",nav=money(nav_c),execution_allowed=False,
                    orders_allowed=False,real_execution=False,actual_cost="NOT_TESTED",returns="NOT_TESTED",
                    OFF=dict(positions=off,allocated=money(off_total),cash=money(nav_c-off_total)),
                    risk=dict(gross_cap=None if risk is None else str(risk),evidence_id=payload["risk"]["evidence_id"]),
                    liquidity=dict(turnover_budget_fraction=None if liq is None else str(liq),evidence_id=payload["liquidity"]["evidence_id"]),
                    ON=None,partial_capacity=None)
        if not enabled:
            result.update(status="DISABLED",reason="SANDBOX_DISABLED_BY_DEFAULT");return result
        partial=[];ceiling=[];reserved=0;capacity_complete=True
        for iid,w,status,cap,eid in rows:
            requested=cents(nav*w)
            if cap is None:
                amount=None;reserved+=requested;capacity_complete=False;reason="UNKNOWN_CAPACITY_RESERVE_CASH"
            else:
                amount=min(requested,cents(cap))
                reason="HALT_ZERO" if status=="HALT" else "CAPACITY_CLIPPED" if amount<requested else "WITHIN_CAPACITY"
            partial.append(dict(id=iid,OFF_amount=money(requested),capacity_status=status,
                                 capacity_proxy=None if cap is None else str(cap),
                                 capacity_ceiling=None if amount is None else money(amount),
                                 reserved_unknown_cash=money(requested if amount is None else 0),
                                 evidence_id=eid,reason=reason))
            ceiling.append(amount)
        total=sum(x or 0 for x in ceiling)
        result["partial_capacity"]=dict(positions=partial,known_ceiling=money(total),reserved_unknown_cash=money(reserved),
                                         capacity_complete=capacity_complete,not_a_complete_plan=True)
        if risk is None or liq is None:
            result.update(status="ABSTAIN_PARTIAL",reason="UNKNOWN_GLOBAL_CONSTRAINT")
            return result
        risk_lim=cents(nav*risk);liq_lim=cents(nav*liq);limit=min(risk_lim,liq_lim)
        on=[];allocated=0
        for row,v in zip(partial,ceiling):
            n=0 if v is None else v if off_total<=limit or off_total==0 else v*limit//off_total
            allocated+=n
            on.append(dict(**row,amount=money(n),global_clipped=v is not None and n<v))
        require(allocated<=off_total and allocated<=limit and allocated<=nav_c,"CONSERVATION_FAILURE","ON")
        require(all(0<=int(Decimal(r["amount"])*100)<=(v or 0) for r,v in zip(on,ceiling)),"CAPACITY_FAILURE","ON")
        result.update(status="PROPOSED_ONLY" if capacity_complete else "PROPOSED_ONLY_PARTIAL_CAPACITY",
                      reason="ALL_CONSTRAINTS_KNOWN" if capacity_complete else "UNKNOWN_STOCK_CASH_RESERVED",
                      ON=dict(positions=on,allocated=money(allocated),cash=money(nav_c-allocated),
                              gross_budget=money(risk_lim),turnover_budget=money(liq_lim),
                              capacity_complete=capacity_complete,reserved_unknown_cash=money(reserved),
                              hypothetical_delta_allocated=money(off_total-allocated),
                              execution_allowed=False))
        return result
def pairs(seq):
    out={}
    for k,v in seq:
        require(k not in out,"DUPLICATE_JSON_KEY","body")
        out[k]=v
    return out
def bad_constant(x):
    raise SandboxError("NONFINITE_JSON","body")
class ExpertConstraintSandbox:
    """Interface compatible in shape only with the local read-only ExpertService."""
    def examples(self):
        return dict(available=True,mode="SYNTHETIC_ONLY",enabled_by_default=False,allowed_action="evaluate_intent",
                    execution_allowed=False,real_allowed=False,orders_allowed=False)
    def run(self,action,body):
        require(action=="evaluate_intent","ACTION_NOT_SUPPORTED","action")
        require(type(body) is bytes and 0<len(body)<=MAX_BODY,"BODY_LIMIT","body")
        try:
            payload=json.loads(body.decode("utf8"),object_pairs_hook=pairs,parse_float=Decimal,parse_constant=bad_constant)
        except SandboxError:
            raise
        except (UnicodeError,ValueError,RecursionError,OverflowError) as e:
            raise SandboxError("INVALID_JSON","body") from e
        return evaluate(payload)

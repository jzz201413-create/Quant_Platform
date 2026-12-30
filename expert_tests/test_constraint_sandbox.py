import copy,json,unittest
from decimal import Decimal as D
from quant_platform.market_expert.constraint_sandbox import evaluate,ExpertConstraintSandbox,SandboxError,MAX_BODY
def item(i,w,status,cap):
    return dict(id="SYN_"+i,weight=w,capacity_status=status,capacity=cap,evidence_id="SYN_CAP_"+i)
def fixture(enabled=True):
    return dict(mode="SYNTHETIC_ONLY",intent="FROM_CASH",enabled=enabled,nav="10000.00",
      positions=[item("A",".40","KNOWN","2500"),item("B",".30","UNKNOWN",None),item("C",".20","HALT","0"),item("D",".10","KNOWN","1000")],
      risk=dict(gross_cap=".5",evidence_id="SYN_R"),liquidity=dict(turnover_budget_fraction=".3",evidence_id="SYN_L"))
# Canonical decimal syntax always has leading 0 (including fractional weights).
def clean(x):
    if isinstance(x,dict):return {k:clean(v) for k,v in x.items()}
    if isinstance(x,list):return [clean(v) for v in x]
    if isinstance(x,str) and x.startswith("."):return "0"+x
    return x
def f():return clean(fixture())
def rejected(case,code=None):
    try:evaluate(case)
    except SandboxError as e:
        if code is not None:assert e.detail["error"]==code,(e.detail,code)
        return
    raise AssertionError("accepted invalid request")
class SandboxTests(unittest.TestCase):
    def test_default_disabled(self):
        x=f();x.pop("enabled");r=evaluate(x)
        self.assertEqual(r["status"],"DISABLED");self.assertIsNone(r["ON"]);self.assertFalse(r["execution_allowed"])
    def test_money_conservation(self):
        r=evaluate(f())
        self.assertEqual(D(r["OFF"]["allocated"])+D(r["OFF"]["cash"]),D(r["nav"]))
        self.assertEqual(D(r["ON"]["allocated"])+D(r["ON"]["cash"]),D(r["nav"]))
        self.assertEqual(sum(D(x["amount"]) for x in r["ON"]["positions"]),D(r["ON"]["allocated"]))
        self.assertLessEqual(D(r["ON"]["allocated"]),D("3000"))
        self.assertLessEqual(D(r["ON"]["allocated"]),D(r["ON"]["gross_budget"]))
    def test_order_independent(self):
        x=f();r=evaluate(x);x["positions"].reverse();self.assertEqual(r,evaluate(x))
    def test_known_capacity_cap(self):
        r=evaluate(f());rows={x["id"]:x for x in r["ON"]["positions"]}
        self.assertLessEqual(D(rows["SYN_A"]["amount"]),D("2500"));self.assertLessEqual(D(rows["SYN_D"]["amount"]),D("1000"))
        self.assertEqual(D(rows["SYN_C"]["amount"]),0);self.assertEqual(rows["SYN_C"]["capacity_proxy"],"0")
    def test_unknown_is_null(self):
        r=evaluate(f());x=next(x for x in r["ON"]["positions"] if x["id"]=="SYN_B")
        self.assertIsNone(x["capacity_proxy"]);self.assertIsNone(x["capacity_ceiling"]);self.assertEqual(x["amount"],"0.00")
        self.assertEqual(x["reason"],"UNKNOWN_CAPACITY_RESERVE_CASH");self.assertEqual(r["ON"]["reserved_unknown_cash"],"3000.00")
    def test_never_reallocate(self):
        x=f();x["risk"]["gross_cap"]="1";x["liquidity"]["turnover_budget_fraction"]="1";r=evaluate(x)
        self.assertEqual(r["ON"]["allocated"],"3500.00");self.assertEqual(r["ON"]["cash"],"6500.00")
    def test_capacity_total_monotone(self):
        x=f();r=evaluate(x);x["positions"][0]["capacity"]="1000";s=evaluate(x)
        self.assertLessEqual(D(s["ON"]["allocated"]),D(r["ON"]["allocated"]))
        # No capacity redistribution: fixed OFF denominator guarantees nondecreasing total for larger individual capacity.
        x["risk"]["gross_cap"]="1";x["liquidity"]["turnover_budget_fraction"]="1"
        low=evaluate(x);x["positions"][0]["capacity"]="2000";high=evaluate(x)
        self.assertLessEqual(D(low["ON"]["allocated"]),D(high["ON"]["allocated"]))
    def test_unknown_never_increases_others(self):
        x=f();unknown=evaluate(x);x["positions"][1]["capacity_status"]="KNOWN";x["positions"][1]["capacity"]="3000";known=evaluate(x)
        for u,k in zip(unknown["ON"]["positions"],known["ON"]["positions"]):
            if u["id"]!="SYN_B":self.assertEqual(u["amount"],k["amount"])
        self.assertLess(D(unknown["ON"]["allocated"]),D(known["ON"]["allocated"]))
    def test_global_cap_monotone(self):
        x=f();r=evaluate(x);x["liquidity"]["turnover_budget_fraction"]="0.2";s=evaluate(x)
        for a,b in zip(r["ON"]["positions"],s["ON"]["positions"]):self.assertLessEqual(D(b["amount"]),D(a["amount"]))
    def test_unknown_risk_partial(self):
        x=f();x["risk"]["gross_cap"]=None;r=evaluate(x)
        self.assertEqual(r["status"],"ABSTAIN_PARTIAL");self.assertIsNone(r["ON"]);self.assertTrue(r["partial_capacity"]["not_a_complete_plan"])
        self.assertEqual(r["liquidity"]["turnover_budget_fraction"],"0.3")
    def test_unknown_liq_partial(self):
        x=f();x["liquidity"]["turnover_budget_fraction"]=None;r=evaluate(x)
        self.assertIsNone(r["ON"]);self.assertEqual(r["risk"]["gross_cap"],"0.5")
    def test_zero_global_cap(self):
        x=f();x["risk"]["gross_cap"]="0";r=evaluate(x);self.assertEqual(r["ON"]["allocated"],"0.00")
    def test_rounding_no_redistribution(self):
        x=f();x.update(nav="0.05",positions=[item("A","0.5","KNOWN","1"),item("B","0.5","KNOWN","1")]);x["risk"]["gross_cap"]="1";x["liquidity"]["turnover_budget_fraction"]="1"
        r=evaluate(x);self.assertEqual(r["ON"]["allocated"],"0.04");self.assertEqual(r["ON"]["cash"],"0.01")
    def test_fractional_capacity_floor(self):
        x=f();x["positions"][0]["capacity"]="0.009";r=evaluate(x)
        self.assertEqual(r["ON"]["positions"][0]["capacity_ceiling"],"0.00")
    def test_large_nav_exact(self):
        x=f();x["nav"]="1000000000000";r=evaluate(x)
        self.assertEqual(D(r["ON"]["allocated"])+D(r["ON"]["cash"]),D(r["nav"]))
    def test_bad_unknown_halt(self):
        x=f();x["positions"][1]["capacity"]="0";rejected(x,"UNKNOWN_MUST_BE_NULL")
        x=f();x["positions"][2]["capacity"]="1";rejected(x,"HALT_MUST_BE_ZERO")
    def test_duplicate(self):
        x=f();x["positions"][1]["id"]=x["positions"][0]["id"];rejected(x,"DUPLICATE_ID")
    def test_weight_sum(self):
        x=f();x["positions"][0]["weight"]="0.9";rejected(x,"WEIGHT_SUM")
    def test_invalid_number(self):
        for val in ("-1","1e10","NaN","Infinity","0.001",True):
            x=f();x["nav"]=val;rejected(x)
        for val in ("1.1","-0.1",None,True):
            x=f();x["positions"][0]["weight"]=val;rejected(x)
    def test_real_inputs_rejected(self):
        x=f();x["mode"]="REAL";rejected(x,"REAL_DISABLED")
        x=f();x["intent"]="SELL";rejected(x,"NOT_SUPPORTED")
        x=f();x["prior_positions"]={};rejected(x,"INVALID_FIELDS")
        x=f();x["positions"][0]["id"]="600000";rejected(x,"SYNTHETIC_ID_REQUIRED")
        x=f();x["orders_allowed"]=True;rejected(x,"INVALID_FIELDS")
    def test_invalid_evidence(self):
        x=f();x["risk"]["evidence_id"]="";rejected(x,"SYNTHETIC_ID_REQUIRED")
    def test_api_action_and_body(self):
        a=ExpertConstraintSandbox()
        self.assertFalse(a.examples()["enabled_by_default"])
        self.assertFalse(a.run("evaluate_intent",json.dumps(f()).encode())["execution_allowed"])
        for action,body in [("execute",b"{}"),("evaluate_intent",b""),("evaluate_intent",b"x"*(MAX_BODY+1)),("evaluate_intent",b'{"x":1,"x":2}'),("evaluate_intent",b'{"x":NaN}'),("evaluate_intent",b'{"x":' + b"1"*5000+b"}")]:
            with self.assertRaises(SandboxError):a.run(action,body)
if __name__=="__main__":unittest.main(verbosity=2)

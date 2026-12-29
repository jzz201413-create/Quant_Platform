"""Run from project root. Reuses the same frozen profiles and engine."""
from pathlib import Path
import sys
from ..cli import frozen
from ..schema import read, canon, ROOT
from ..engine import compare, classify

def demo():
    p,q=[frozen(ROOT/'frozen'/'baseline_market'/v/'profile.json') for v in ('1.0.0','1.0.1')]
    diff=compare(read(ROOT/'fixtures'/'SYN_classroom.json'),p,q)
    # Additional isolated calibration exercise, not a market observation.
    rows=[dict(percentile_short=x,direction=1,quality=1) for x in (.75,.97)]
    diff['isolated_percentile_exercise']=[
        dict(lower=x,upper=.9,RA_p=.75,A_p=.97,result=classify(dict(p['axes'][0],lower=x,upper=.9),rows))
        for x in (.8,.7)]
    diff['counterfactual_fee']=[dict(assumed_base=10000,basis_points=bp,fee=10000*bp/10000) for bp in (3,6)]
    return diff
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    print(canon(demo()))

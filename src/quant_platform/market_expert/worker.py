"""One bounded synthetic evaluation in the existing local factor interpreter."""
import sys,json
from .schema import ROOT,read,validate,tree,pairs,canon,check,Reject
from .engine import evaluate_state,compare
MAX_BODY=131072

def main():
    check(len(sys.argv)==2 and sys.argv[1] in ("validate","evaluate","compare"),"UNSAFE_CONFIG","action")
    action=sys.argv[1]
    raw=sys.stdin.buffer.read(MAX_BODY+1)
    check(0<len(raw)<=MAX_BODY,"UNSAFE_CONFIG","body")
    payload=json.loads(raw.decode("utf-8"),object_pairs_hook=pairs)
    check(type(payload) is dict and set(payload)==({"profile","other"} if action=="compare" else {"profile"}),"PROFILE_SCHEMA_INVALID","body")
    p=payload["profile"]
    validate(p)
    if action=="validate":return validate(p)
    fixture=read(ROOT/"fixtures/SYN_classroom.json")
    if action=="compare":
        q=payload["other"];validate(q)
        return compare(fixture,p,q)
    return evaluate_state(fixture,p)

if __name__=="__main__":
    try:
        sys.stdout.write(canon(main()))
    except Reject as e:
        sys.stdout.write(canon(e.detail));sys.exit(2)
    except (ValueError,TypeError,OverflowError,RecursionError,UnicodeError):
        sys.stdout.write(canon({"error":"INVALID_INPUT","path":"body","reason":"Invalid declaration","retryable":False}));sys.exit(2)

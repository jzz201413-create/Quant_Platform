"""Run from the independent project root. All responses default to JSON."""
import argparse, sys
from .engine import evaluate_state, compare, render
from .schema import ROOT, read, local, validate, check, Reject, canon, sha

def freeze(p,dest):
    meta=validate(p)
    base=local(dest)
    check(base.relative_to(ROOT).parts[0] in ('frozen','sandbox','test_imports'),'UNSAFE_CONFIG','dest')
    folder=local(base/p['profile_id']/p['profile_version'])
    check(base in folder.parents,'UNSAFE_CONFIG','dest')
    try: folder.mkdir(parents=True,exist_ok=False)
    except FileExistsError: raise Reject('DUPLICATE_ID','version','create a new version')
    for name,obj in [('profile',p),('metadata',meta)]:
        with (folder/(name+'.json')).open('x',encoding='utf8',newline='') as f: f.write(canon(obj))
    return dict(meta,path=(folder/'profile.json').relative_to(ROOT).as_posix())

def frozen(path):
    file=local(path)
    p=read(file)
    meta=validate(p)
    check(file.name=='profile.json' and file.parent.name==p['profile_version'] and
          file.parent.parent.name==p['profile_id'] and file.read_bytes()==canon(p).encode() and
          read(file.with_name('metadata.json'))==meta,'UNSAFE_CONFIG','freeze hash')
    return p

def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='action',required=True)
    for key in ('validate','import','evaluate','compare'):
        ap=sub.add_parser(key)
        ap.add_argument('--profile',required=True)
        if key=='import': ap.add_argument('--dest',required=True)
        if key in ('evaluate','compare'): ap.add_argument('--input',required=True)
        if key=='evaluate': ap.add_argument('--format',choices=['json','zh','en'],default='json')
        if key=='compare': ap.add_argument('--other',required=True)
    sandbox=sub.add_parser('evaluate_intent',help='Synthetic from-cash constraint sandbox (stdin only)')
    sandbox.add_argument('--enable-constraints',action='store_true')
    args=parser.parse_args()
    if args.action=='evaluate_intent':
        check(args.enable_constraints,'UNSAFE_CONFIG','feature flag')
        from .constraint_bridge import evaluate_intent,SandboxError,MAX_BODY
        try:return evaluate_intent(sys.stdin.buffer.read(MAX_BODY+1))
        except SandboxError as exc:
            raise Reject(exc.detail['error'],exc.detail['path'],'Synthetic constraint rejected') from None
    if args.action=='validate': return validate(read(args.profile))
    if args.action=='import': return freeze(read(args.profile),args.dest)
    p=frozen(args.profile)
    m=read(args.input)
    if args.action=='compare': return compare(m,p,frozen(args.other))
    card=evaluate_state(m,p)
    return card if args.format=='json' else render(card,args.format)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        result=main()
        print(result if isinstance(result,str) else canon(result))
    except Reject as e:
        print(canon(e.detail))
        sys.exit(2)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError) as e:
        print(canon(dict(error='INVALID_INPUT',path='input',reason=str(e),retryable=False)))
        sys.exit(2)

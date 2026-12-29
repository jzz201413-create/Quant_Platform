import unittest, json, sys, subprocess, tempfile
from copy import deepcopy
from quant_platform.market_expert.schema import ROOT, read, validate, Reject, PROFILE, local, tree
from quant_platform.market_expert.registry import sha, np, residuals, resonance, relative, impact, sectors, breadth, OPS
from quant_platform.market_expert.fixture import generate, panel, open_fixture, manifest
from quant_platform.market_expert.engine import summarize, classify, percentile, propose_overlay, evaluate_state, render
from quant_platform.market_expert.cli import frozen, freeze
from quant_platform.market_expert.tutorial.demo import demo

P=read(ROOT/'profiles/baseline_market_v1.json')
Q=read(ROOT/'profiles/classroom_v2.json')
M=read(ROOT/'fixtures/SYN_classroom.json')
A=str(ROOT/'frozen/baseline_market/1.0.0/profile.json')
B=str(ROOT/'frozen/baseline_market/1.0.1/profile.json')

class Profile(unittest.TestCase):
    def test_schema(self):
        self.assertEqual(PROFILE,json.loads((ROOT/'profile.schema.json').read_text(encoding='utf8')))
        try: import jsonschema
        except ImportError: self.skipTest('no optional jsonschema')
        for p in (P,Q): jsonschema.validate(p,PROFILE)
    def test_versions(self):
        self.assertEqual(frozen(A),P)
        self.assertEqual(frozen(B),Q)
        self.assertNotEqual(validate(P)['profile_hash'],validate(Q)['profile_hash'])
        self.assertRaises(Reject,freeze,P,ROOT/'frozen')
    def test_paths(self):
        for path in ('../a.json','https://bad.test/file','/etc/passwd'):
            self.assertRaises(Reject,local,path)
        self.assertRaises(Reject,freeze,P,ROOT/'profiles')
    def test_duplicate_nonfinite_depth(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            f=local(tmp)/'bad.json'
            for data in ['{"a":1,"a":2}','[NaN]','[Infinity]','['*25+']'*25,'x'*512001]:
                f.write_text(data,encoding='utf8')
                self.assertRaises(Reject,read,f)
    def test_tampered_freeze(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            folder=local(tmp)/'baseline_market'/'1.0.0'
            folder.mkdir(parents=True)
            file=folder/'profile.json'
            from quant_platform.market_expert.registry import canon
            file.write_bytes(canon(dict(P,title='changed')).encode())
            (folder/'metadata.json').write_bytes(canon(validate(P)).encode())
            self.assertRaises(Reject,frozen,file)
    def test_axes(self):
        p=deepcopy(P)
        p['axes']=p['axes'][:2]
        p['axes'][0].update(enabled=False)
        p['axes'][1].update(rule='weighted',weights=[.3,.7])
        p['metrics'][0].update(window=30,reference_short=100)
        validate(p)
        self.assertEqual(len(evaluate_state(M,p)['axes']),1)

def negative(path,value,code):
    def case(self):
        p=deepcopy(P)
        keys=path.split('.')
        box=p
        for k in keys[:-1]: box=box[int(k) if k.isdigit() else k]
        if value is ...: del box[keys[-1]]
        else: box[keys[-1]]=value
        with self.assertRaises(Reject) as error: validate(p)
        self.assertEqual(error.exception.detail['error'],code)
    return case
for name,path,value,code in [
 ('schema_version','schema_version','9','UNSUPPORTED_SCHEMA_VERSION'),
 ('unknown','metrics.0.registry_key','mystery','UNKNOWN_OPERATOR'),
 ('algorithm','metrics.0.algorithm_version','2','PROFILE_SCHEMA_INVALID'),
 ('unsafe','metrics.0.alias','exec(42)','UNSAFE_CONFIG'),
 ('url','title','https://x.org/p','UNSAFE_CONFIG'),
 ('script','metrics.0.params',{'command':'hello'},'PROFILE_SCHEMA_INVALID'),
 ('unsafe_path','title','../private','UNSAFE_CONFIG'),
 ('weight','axes.0.weights',[.2,.3],'PARAM_OUT_OF_RANGE'),
 ('window','metrics.0.window',4,'PARAM_OUT_OF_RANGE'),
 ('bool_window','metrics.0.window',True,'PARAM_OUT_OF_RANGE'),
 ('ar_window','metrics.8.window',21,'PARAM_OUT_OF_RANGE'),
 ('cycle','metrics.0.dependencies',['relative_amount'],'DEPENDENCY_CYCLE'),
 ('duplicate','axes.0.id','T','DUPLICATE_ID'),
 ('no_source','sources',[],'SOURCE_NOT_VERIFIED'),
 ('bad_ref','metrics.0.source_refs',['missing'],'SOURCE_NOT_VERIFIED'),
 ('no_endorsement','non_endorsement',False,'PROFILE_SCHEMA_INVALID'),
 ('no_counter','education.0.counterexamples',[],'EDUCATION_INCOMPLETE'),
 ('no_assumption','education.0.assumptions',...,'EDUCATION_INCOMPLETE'),
 ('no_link','metrics.0.education_id','missing','EDUCATION_INCOMPLETE'),
 ('enable','risk_overlay.enabled',True,'PROFILE_SCHEMA_INVALID'),
 ('claimed','validation.status','REAL_TESTED','PROFILE_SCHEMA_INVALID')]:
    setattr(Profile,'test_'+name,negative(path,value,code))

class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.data=generate()
    def test_mode(self):
        for m in [dict(M,mode='REAL'),dict(M,Y=[1]),dict(M,asof='2099-01-01'),dict(M,pool_hash='bad')]:
            self.assertRaises(Reject,open_fixture,m)
    def test_time_and_fields(self):
        for change in [dict(date='2099-01-01'),dict(available_at=M['asof'][:10]+'T18:00:00+08:00'),
                       dict(available_at=M['asof'][:10]+'T15:00:00+08:00'),dict(date=self.data[1][-2]),
                       dict(Y=5),dict(adj_close=[np.nan]*200),dict(raw_amount=[None]*200)]:
            pool,cal,daily,index=self.data
            self.assertRaises(Reject,panel,pool,cal,daily[:-1]+[dict(daily[-1],**change)],index,M['asof'])
        pool,cal,daily,index=self.data
        self.assertRaises(Reject,panel,pool,cal,daily[:-1],index,M['asof'])
        self.assertRaises(Reject,panel,pool,cal,daily,index[:-1]+[{'date':cal[-1]}],M['asof'])
    def test_halt(self):
        pool,cal,daily,index=deepcopy(self.data)
        daily[-2]['raw_amount'][0]=0
        self.assertRaises(Reject,panel,pool,cal,daily,index,M['asof'])
        daily[-2]['trade_status'][0]='SYN_AUDITED_HALT'
        x=panel(pool,cal,daily,index,M['asof'])
        self.assertEqual(x.amount[-2,0],0)
        daily[-2]['trade_status'][0]='UNKNOWN'
        self.assertTrue(np.isnan(panel(pool,cal,daily,index,M['asof']).amount[-2,0]))
    def test_past_only(self):
        x=panel(*self.data,M['asof'])
        before=relative(x,200,20)['value']
        a=impact(x,200,20)
        x.amount[200]*=2
        x.impact[200]+=99
        self.assertAlmostEqual(relative(x,200,20)['value'],2*before)
        self.assertEqual(impact(x,200,20),a)
        x.p[:]=10
        self.assertEqual(breadth(x,200,20)['value'],0)
    def test_prefix(self):
        more=generate(215)
        x=panel(*self.data,M['asof'])
        y=panel(*more,more[1][-1]+'T17:00:00+08:00')
        y.amount[201:]*=1000
        for m in P['metrics']:
            self.assertEqual(summarize(x,m,200,.8,{}),summarize(y,m,200,.8,{}))
    def test_ref_delta(self):
        x=panel(*self.data,M['asof'])
        m=P['metrics'][0]
        now,old=[summarize(x,m,t,.8,{}) for t in [200,190]]
        self.assertEqual(now['delta10_p120'],now['percentile_short']-old['percentile_short'])
        self.assertIsNone(now['percentile_long'])
        x.ok[190,0]=False
        self.assertIsNone(summarize(x,m,200,.8,{})['delta10_raw'])
    def test_reference(self):
        f=lambda i:dict(value=2,sample_hash='S')
        self.assertEqual(percentile(f,120,120)[2],'CONSTANT_REFERENCE')
        self.assertEqual(percentile(f,749,750)[2],'INCOMPLETE_CALENDAR')
        g=lambda i:dict(value=[1,2,2,3,4,2][i],sample_hash='S')
        self.assertAlmostEqual(percentile(g,5,5)[0],.4)
        h=lambda i:dict(value=i if i>=125 else None,sample_hash='S')
        self.assertEqual(percentile(h,750,750), (1,625,None))
    def test_cell_and_industry(self):
        x=panel(*self.data,M['asof'])
        x.ok[200,:11]=False
        self.assertIsNone(relative(x,200,20)['value'])
        x.sector[:]=1
        self.assertIsNone(sectors(x,200,20,False)['value'])
    def test_leave_one_out(self):
        z=residuals(np.arange(6,dtype=float)[None,:],np.zeros(6))
        self.assertAlmostEqual(z[0,0],-3)
        self.assertAlmostEqual(z[0,5],3)
        self.assertRaises(ValueError,residuals,np.ones((3,5)),np.zeros(5))
    def test_ar_different_sample(self):
        x=panel(*self.data,M['asof'])
        key='industry_residual_absorption'
        m=next(row for row in P['metrics'] if row['registry_key']==key)
        # Simulate a cached old observation from another frozen pool.
        wrong=dict(resonance(x,190,20),sample_hash='other')
        r=summarize(x,m,200,.8,{(key,20,190):wrong})
        self.assertIsNone(r['delta10_raw'])
        self.assertIsNone(r['delta10_p120'])
        self.assertEqual(r['reference_count'],119)
    def test_ar(self):
        x=panel(*self.data,M['asof'])
        r=resonance(x,200,20)
        self.assertEqual((r['N'],r['K']),(200,4))
        self.assertAlmostEqual(r['trace'],200)
        self.assertTrue(0<=r['shrinkage']<=1)
        self.assertTrue(0<r['diagnostic_unshrunk']<=1)
        for value in (np.nan,np.inf,0):
            x.ret[-20:,0]=value
            self.assertIsNone(resonance(x,200,20)['value'])
    def test_flags(self):
        def status(i,p,q,u=1,v=.4):
            return classify(P['axes'][i],[dict(value=x,percentile_short=y,quality=1,direction=1) for x,y in [(u,p),(v,q)]])[0]
        for i in range(3): self.assertEqual(status(i,.9,.9 if i!=2 else .1),'DIVERGENT')
        self.assertEqual(status(2,.9,.9),'HIGH')
        self.assertEqual(status(2,.1,.1),'LOW')
        self.assertEqual(status(3,.9,.1),'SEPARATE')
        self.assertEqual(status(1,.9,.9,1,.6),'STRONG_UP')
        self.assertEqual(status(0,.9,.1),'EASE')
    def test_card(self):
        a=evaluate_state(M,P)
        self.assertEqual(a,evaluate_state(M,P))
        self.assertEqual(a['snapshot_hash'],sha({k:v for k,v in a.items() if k!='snapshot_hash'}))
        for lang in ('zh','en'): self.assertIn(a['snapshot_hash'],render(a,lang))
        self.assertFalse(a['execution_allowed'] or a['real_allowed'])
        self.assertIsNone(propose_overlay('x','y','z')['exposure_multiplier_or_null'])
        for r in a['optional'][2:]: self.assertIsNone(r['value'])
        self.assertIn('auction_volume',a['missing_evidence'])
    def test_lesson(self):
        d=demo()['differences']
        self.assertNotEqual(d['before_axes'][0]['status'],d['after_axes'][0]['status'])
        self.assertEqual(d['before_axes'][1:],d['after_axes'][1:])
        self.assertEqual(d['observed_cost_proxy_change_or_unknown'],'UNKNOWN')
        self.assertEqual(len(d['changed_params']),2)

class Entry(unittest.TestCase):
    def test_cli(self):
        def call(*args,code=0):
            z=subprocess.run([sys.executable,'-B','-m','quant_platform.market_expert.cli',*args],cwd=ROOT,capture_output=True)
            self.assertEqual(z.returncode,code,z.stdout+z.stderr)
            return json.loads(z.stdout)
        src=['--profile','profiles/baseline_market_v1.json']
        self.assertEqual(call('validate',*src)['profile_hash'],sha(P))
        self.assertEqual(call('import',*src,'--dest','frozen',code=2)['error'],'DUPLICATE_ID')
        self.assertEqual(call('validate','--profile','../bad.json',code=2)['error'],'UNSAFE_CONFIG')
        self.assertEqual(call('evaluate','--profile',A,'--input','fixtures/SYN_classroom.json'),evaluate_state(M,P))
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            bad=local(tmp)/'unsafe.json'
            bad.write_text(json.dumps(dict(M,mode='REAL')),encoding='utf8')
            self.assertEqual(call('evaluate','--profile',A,'--input',str(bad),code=2)['error'],'REAL_DISABLED')

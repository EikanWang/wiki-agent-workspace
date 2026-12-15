"""Check this handoff, never credit it as product acceptance. Python 3.12 and Node 20+."""
import csv,hashlib,subprocess,json,sys,re,os,tempfile
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]
def need(ok,msg):
 if not ok:raise ValueError(msg)
def read(p):return (BASE/p).read_text(encoding='utf-8-sig')
def doc(p):return json.loads(read(p))
def rows(p):return list(csv.DictReader(read(p).splitlines()))
def manifest(root):
 # Discover regular files first. Never open a path supplied by the manifest.
 folder=BASE/root
 def linked(p):return p.is_symlink() or p.is_junction()
 need(folder.is_dir() and not linked(folder),'Invalid distribution root '+str(root))
 files={}
 def visit(directory):
  for p in directory.iterdir():
   name=p.relative_to(folder).as_posix()
   need(not linked(p),'Link or junction in distribution '+name)
   if p.name=='.git':continue
   if p.is_dir():
    if p.name not in ('__pycache__','__MACOSX'):visit(p)
    continue
   need(p.is_file(),'Non-regular file '+name)
   if p.name.casefold() in ('.ds_store','thumbs.db','desktop.ini') or p.name.startswith('._'):continue
   files[name]=p
 visit(folder)
 index=files.pop('SHA256SUMS.txt',None)
 need(index is not None,'Missing SHA256SUMS.txt in '+str(root))
 expected={}
 canonical=set()
 for i,line in enumerate(index.read_text(encoding='utf-8-sig').splitlines(),1):
  sha,sep,name=line.partition('  ')
  need(re.fullmatch('[0-9a-f]{64}',sha) and sep and name and name==name.strip()
       and not re.search(r'[:\\\x00-\x1f\x7f]',name)
       and all(part not in ('','.','..') and not part.endswith((' ','.')) for part in name.split('/')),
       f'Invalid SHA256SUMS.txt line {i} in {root}')
  need(name.casefold() not in canonical,'Duplicate manifest path '+name)
  canonical.add(name.casefold())
  expected[name]=sha
 need(expected,'Empty SHA256SUMS.txt in '+str(root))
 need(expected.keys()==files.keys(),
      f'Inventory mismatch in {root}. Missing {sorted(expected.keys()-files.keys())}. Unlisted {sorted(files.keys()-expected.keys())}.')
 for name,p in files.items():
  with p.open('rb') as source:
   need(hashlib.file_digest(source,'sha256').hexdigest()==expected[name],'Payload differs '+name)
 print(f'PASS · {root} · {len(files)} listed files, complete inventory and SHA-256 digests')
def plan():
 p=doc('plans/Build_Order.json')
 ts=p['tasks'];ids=[t['id'] for t in ts];stages=p['slices']
 need(len(ids)==len(set(ids))==40,'40 unique tasks')
 need([a['id'] for a in stages]==['S0','S1','S2','S3','S4','S4W','S4P','S5','G1','G2'],'delivery order')
 need([m for a in stages for m in a['migrations']]==['%03d'%i for i in range(1,9)],'migration order')
 need(sum((a['tasks'] for a in stages),[])==ids,'ordered stage coverage')
 need(p['applicationAcceptance']=='unverified','No pre-approval')
 need(p['mvpCandidate']=='U01' and p['authoringMvp']=='U03' and p['fullProduct']=='L04','delivery gates')
 completed=set();prior=set();required={}
 lookup={t['id']:t for t in ts}
 for s in stages:
  need(set(s['requires'])<=prior,'slice dependencies')
  prior.add(s['id'])
  for f in s['inputs']:need((BASE/f).is_file(),f)
  for key in s['tasks']:
   t=lookup[key]
   need(t['status']=='unverified' and t['slice']==s['id'],'task status or slice')
   need(set(t['requires'])<=completed and all(t[k].strip() for k in ('owner','proof','deliverable','acceptance')),key)
   completed.add(key)
   required[key]=set(t['requires'])
   for q in t['requires']:required[key]|=required[q]
 need({'W03','P03'}<=required['U01'] and 'W03' not in required['P01'] and 'P03' not in required['W01'],'two independent tracks')
 need(required['U03']==set(ids[:ids.index('U03')]) and required['L04']==set(ids[:-1]),'incomplete release closure')
 need([{k:v for k,v in t.items() if k!='status'}|{'requires':' '.join(t['requires'])} for t in ts]==rows('plans/Tasks.csv'),'CSV/JSON disagreement')
 evidence=rows('plans/Evidence.csv')
 need(ids==[e['task'] for e in evidence] and all(e['status']=='unverified' and e['expected']==lookup[e['task']]['acceptance'] and e['proof']==lookup[e['task']]['proof'] and not e['actual'] for e in evidence),'blank evidence')
 v=doc(p['legacy'])
 need([x['id'] for x in v['stages']]==['M'+str(i) for i in range(7)],'release gates')
 need(len(rows('reference/baseline/V13/acceptance/Cases.csv'))==266,'case rows')
 print('PASS · 40 tasks, two independent domain tracks, 8 migrations and the inherited plan')
def language():
 p=doc('plans/Build_Order.json')
 need(p['release']=='V15.4' and p['modeGates']=={'Run Time':'U03','Design Time':'N06','Design Time withheld-domain test':'L03'},'delivery milestones')
 tasks={t['id']:t for t in p['tasks']}
 need([tasks['N%02d'%i]['slice'] for i in range(1,7)]==['S1','S2','S2','S3','S5','G1'],'new tasks')
 for k,v in {'N01':'A04','N03':'N02','N04':'D03','B01':'N04','U01':'N05','N06':'L02','L03':'N06'}.items():need(v in tasks[k]['requires'],k)
 cases=rows(p['naturalLanguageCases'])
 expected=['%s-%02d'%(family,i+1) for family,n in [('RT',20),('HU',2),('DT',7),('GX',1)] for i in range(n)]
 need([t['id'] for t in cases]==expected,'30 unique cases in release order')
 req=set();matrix=read('docs/NL_Acceptance.md');spec=read('docs/Natural_Language.md')
 need(len(set(q['action'] for q in cases))==30,'duplicate challenge')
 for r in cases:
  need(r['slice']==tasks[r['task']]['slice'] and r['status']=='unverified' and not any(r[k] for k in ('observed','buildSha256','evidenceRef','reviewer')),'premature pass or wrong task '+r['id'])
  need('| {id} · {task} | {action} | {expected} | {evidence} |'.format(**r) in matrix,r['id'])
  req.update(r['requirements'].split())
 need(req=={'NL-%02d'%i for i in range(1,13)} and all(x in spec for x in req),'requirement traceability')
 examples=doc('fixtures/language-trials.json')['examples']
 need(len(examples)==6 and all(x['case'] in expected for x in examples),'trial list')
 request,task=map(json.loads,re.findall(r'\x60\x60\x60json\n(.*?)\n\x60\x60\x60',spec,re.S))
 msgs=examples[0]['messages']
 need(msgs[0]==request['text'] and not task['openFields'],'request example')
 def span(o):
  start,end=o['bytes'];return msgs[int(o['version'].split('-')[1])-1].encode('utf8')[start:end].decode('utf8')
 for key,v in task['parameters'].items():need(span(task['origins'][key])==v,'origin '+key)
 need([span(x) for x in task['origins']['criticalQuestions'][:2]]==['support','CI verify'],'evidence question origins')
 need(examples[3]['observations']['businessCalls']==0 and examples[3]['profile'] is None,'no fabricated hardware')
 for e in examples[1:3]:
  obs=e['observations'];medians=[100,76,69];stop=next(i for i,n in enumerate(medians) if n<=obs['targetUs'])
  need(obs['finalMedianUs']==medians[stop] and obs['promotions']==stop,'goal outcome')
 need(all(e['observations']['runCount']==0 and e['observations']['draftWritesBeforeApply']==0 for e in examples[4:]),'authoring isolation')
 h=read('index.html')
 topics=json.JSONDecoder().raw_decode(h.split('const pages=',1)[1])[0]
 need(len(topics)==47 and all(g[-1] in topics for g in doc('plans/guide.json')),'guide details')
 for k in expected:need(k in topics['NL cases'],k+' in guide')
 print('PASS · 12 requirements, 30 case links, 6 trial records, UTF-8 spans and 47 reading topics')

def pages():
 h=read('index.html')
 for path in [*BASE.glob('*.md'),*(BASE/'docs').glob('*.md'),*(BASE/'fixtures').glob('*.md'),*(BASE/'milestones').rglob('*.md')]:
  for loc in re.findall(r'\[[^\]]*\]\(([^)]+)\)',path.read_text(encoding='utf-8')):
   if '://' in loc or loc.startswith('#'):continue
   need((path.parent/loc.split('#')[0]).is_file(),str(path)+' -> '+loc)
 for k in ['wiki','performance']:
  project=doc('examples/'+k+'.json')
  need(json.dumps(project,ensure_ascii=True,separators=(',',':')).replace('<',r'\u003c') in h,k+' example out of date')
 need(len(doc('plans/guide.json'))==20,'guide length')
 for row in doc('plans/guide.json'):need(json.dumps(row[1],ensure_ascii=True)[1:-1] in h,row[1])
 for key in ['expr','flow','edit','model']:
  need(read('reference/app/'+key+'.js') in h,'shared module '+key)
 need('script src=' not in h and (BASE/'Agent_Studio_V15_4.pdf').read_bytes().startswith(b'%PDF'),'companion files')
 scripts=re.findall(r'<script>(.*?)</script>',h,re.S)
 need(len(scripts)==7,'standalone scripts')
 for code in scripts:subprocess.run(['node','--check','-'],input=code.encode('utf-8'),check=True)
 import build_map
 topics=json.JSONDecoder().raw_decode(h.split('const pages=',1)[1])[0]
 need(build_map.content() in read('Feature_Map.html') and topics['Coverage explorer']==build_map.content(),'Map drift')
 need(all(read('checks/'+x+'.js') in h for x in ['input_bridge','input_panel']),'Input exercise sources')
 need('Try input' in topics and 'data-practice-input' in topics['Try input'],'Input exercise link')
 need(read('checks/rehearsal.js') in h,'Rehearsal source')
 print('PASS · Markdown paths, guide topics, both embedded examples and seven script syntax checks')
def suite(where):
 args=['node','--test',*[str(t.relative_to(where)) for t in sorted((where/'tests').glob('*.test.cjs'))]]
 a=subprocess.run(args,cwd=where,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 val=a.stdout.decode('utf-8','replace')
 if a.returncode: print(val);raise RuntimeError('failed Node tests')
 print('PASS · '+('reference' if where!=BASE else 'new projects')+' · '+' / '.join(re.findall(r'\b(?:tests|pass|fail|skipped) [0-9]+',val)[-4:]))
def full():
 env=os.environ.copy();env.pop('STUDIO_DB',None);env['PYTHONUTF8']='1';env['PYTHONDONTWRITEBYTECODE']='1'
 b=BASE/'reference/baseline'
 subprocess.run([sys.executable,'-B',str(b/'checks/verify_handoff.py')],cwd=b,env=env,check=True)
 with tempfile.TemporaryDirectory() as home:
  out=Path(home)/'cold-app'
  subprocess.run([sys.executable,'-B',str(b/'V13/bootstrap.py'),str(out)],cwd=home,env=env,check=True)
  need(len([c for c in out.rglob('*') if c.is_file()])==15,'M0 source count')
  def call(*args):return json.loads(subprocess.check_output([sys.executable,'-B','manage.py',*args],cwd=out,env=env))
  info=call('doctor')
  need(info['profile']=='local' and not info['externalEffects'] and info['json']
       and not Path(info['db']).exists(),'doctor must be local and leave the store uncreated')
  store=call('init');need(store['ready'] and store['schema']==2 and store['pin']=='probe.increment@1'
                         and store==call('status')==call('init'),'initial store')
  # Each CLI command and worker tick starts in a new process against one local store.
  enqueue=('enqueue','--key','first','--value')
  rid=call(*enqueue,'7')['id']
  need(re.fullmatch('[0-9a-f]{32}',rid),'unexpected generated run ID')
  queued=call('read',rid)
  events=[{'seq':1,'kind':'queued'}]
  need(queued['id']==rid and queued['state']=='queued' and queued['value']==7
       and queued['ref']==store['pin'] and queued['result'] is None and queued['events']==events,
       'initial probe state or events')
  def tick():
   script='from studio import worker; print(int(worker.tick()))'
   return int(subprocess.check_output([sys.executable,'-B','-c',script],cwd=out,env=env))
  need(tick()==1,'worker did not consume the probe')
  done=dict(queued,state='completed',result=8,events=events+[{'seq':2,'kind':'completed'}])
  need(call('read',rid)==done,'completed probe result or events')
  need(call(*enqueue,'7')=={'id':rid} and tick()==0,'replay created work or changed run ID')
  conflict=subprocess.run([sys.executable,'-B','manage.py',*enqueue,'8'],cwd=out,env=env,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  need(conflict.returncode!=0 and not conflict.stdout
       and b'key already used with another value' in conflict.stderr,'missing request conflict')
  need(tick()==0 and call('read',rid)==done,'repeat or conflict changed the stored run')
  print('PASS · M0 queued 7, completed 8, two ordered events, same-ID replay, changed-value conflict and ticks 1/0/0')
  subprocess.run([sys.executable,'-B','-m','unittest','discover','-s','tests'],cwd=out,env=env,check=True)
 print('PASS · clean generated application and M0 tests')
if __name__=='__main__':
 need(sys.argv[1:] in ([],['--full']),'use verify.py [--full]')
 manifest(Path('.'))
 manifest(Path('reference'))
 manifest(Path('reference/baseline'))
 from check_milestones import run as milestone_checks
 from check_coverage import run as coverage
 plan();pages();language();milestone_checks();coverage();suite(BASE);suite(BASE/'reference')
 if '--full' in sys.argv:
  subprocess.run([sys.executable,'-B',str(BASE/'checks/test_review_evidence.py')],cwd=BASE,check=True)
  subprocess.run(['node','checks/test_input.cjs'],cwd=BASE,check=True)
  subprocess.run(['node','checks/test_rehearsal.cjs'],cwd=BASE,check=True)
  full()
 print('Handoff checks only. Application acceptance remains open.')

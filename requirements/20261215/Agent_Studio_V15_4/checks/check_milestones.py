"""Check template consistency. Never authorize product work or simulate a signature."""
import csv,json,copy,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def read(path):
 return (ROOT/path).read_text(encoding='utf-8-sig')
def rows(path):
 with (ROOT/path).open(encoding='utf-8-sig',newline='') as f:
  return list(csv.DictReader(f))
def check(ok,why):
 if not ok:raise ValueError(why)

def prerequisites(p):
 tasks = p['tasks']
 ids = [t['id'] for t in tasks]
 check(len(ids) == len(set(ids)) == 40, '40 distinct task receipts')
 check(p['mvpCandidate'] == 'U01' and p['authoringMvp'] == 'U03'
       and p['fullProduct'] == 'L04', 'technical and human checkpoints')
 check(ids[29:32] == ['U01','U02','U03'], 'U01 must close all 30 technical tasks')
 # Compute the closure from the actual graph. Merely listing a task earlier
 # in a plan does not ensure that a parallel executor will wait for it.
 direct, before = {}, {}
 for t in tasks:
  name = t['id']
  parents = set(t['requires'])
  check(len(parents) == len(t['requires']) and parents <= before.keys(),
        name + ' duplicate, forward, cyclic or missing prerequisite')
  direct[name] = parents
  before[name] = parents.union(*(before[x] for x in parents))
 required = {
  'K01': {'A02','A03'}, 'T01': {'A02','A03'}, 'K02': {'K01'},
  'A04': {'K02','T01'}, 'C02': {'C01'}, 'C04': {'C02','C03'},
  'D03': {'D01','D02'}, 'H01': {'D03','T01'}, 'B01': {'H01','N04'},
  'N05': {'W03','P03'}, 'U01': {'N05'}, 'U02': {'U01'}, 'U03': {'U02'},
  'L01': {'U03'}, 'L03': {'N06'}, 'L04': {'L03'}
 }
 for name, parents in required.items():
  check(parents <= direct.get(name,set()), name + ' missing direct prerequisite')
 for name, parents in {
  'C02': {'A02','A03','K01','K02','T01','A04','N01','C01'},
  'H01': {'C02','C03','C04','N02','N03','D01','D02','D03','T01'},
  'W01': {'H01','B01'}, 'P01': {'H01','B01'}
 }.items():
  check(parents <= before.get(name,set()), name + ' incomplete prerequisite closure')
 for name in ('U01','U03','N06','L04'):
  check(before[name] == set(ids[:ids.index(name)]), name + ' bypassed earlier work')

def receipt_scope(tasks, receipts, label):
 check([r['task'] for r in receipts] == [t['id'] for t in tasks],
       label + ' missing, repeated or unassigned task receipt')
 columns = 'task slice proof status reviewer buildSha256 catalogSha256 observedAtUtc runOrTestRef expected actual artifact artifactSha256 defectRef'.split()
 for task, row in zip(tasks,receipts):
  expected = {'task':task['id'],'slice':task['slice'],'proof':task['proof'],
              'status':'unverified','expected':task['acceptance']}
  check(list(row) == columns and task['proof'].strip() and task['acceptance'].strip()
        and all(row.get(k) == v for k,v in expected.items())
        and all(v == '' for k,v in row.items() if k not in expected),
        label + ' invalid blank receipt ' + task['id'])

def technical_scope(tasks, trace):
 # Four human trace rows stay pending for the two human task receipts.
 technical = [r for r in trace if r['rule'] == 'required']
 human = {r['id']:r['task'] for r in trace if r['rule'] == 'human'}
 check(len(trace) == len({r['id'] for r in trace}) == 232 and len(technical) == 228
       and human == {'NATIVE/AUTHOR':'U02','NATIVE/REVIEW':'U03',
                     'NL/HU-01':'U02','NL/HU-02':'U03'},
       'U01 requires 228 technical and four pending human trace rows')
 check(len(tasks) == 30 and tasks[-1]['id'] == 'U01'
       and {r['task'] for r in technical} == {t['id'] for t in tasks}
       and any(r['id'] == 'NATIVE/FREEZE' and r['task'] == 'U01' for r in technical),
       'U01 technical trace must cover all 30 tasks through candidate freeze')

def task_cards(plan, tasks, milestone):
 # Limit comparison to each heading's own block. A prerequisite or proof
 # repeated on an unrelated task cannot make an incomplete card pass.
 cards = re.findall(r'^### ([A-Z][0-9]{2}) · ([^\n]+)\n(.*?)(?=^#{1,3} |\Z)',
                    plan, flags=re.M|re.S)
 check([c[0] for c in cards] == [t['id'] for t in tasks],
       milestone + ' missing, repeated or misplaced task card')
 for (name,owner,body), task in zip(cards,tasks):
  deps = ' + '.join(task['requires']) or 'Empty repository'
  line = f"**Prerequisites** — {deps}. **Evidence** — `{task['proof']}`."
  actual = [s.strip() for s in body.splitlines() if s.strip()]
  check(owner.strip() == task['owner']
        and actual == [task['deliverable'],line,task['acceptance']],
        milestone + ' ' + name + ' card owner, scope, prerequisites or proof')

def policy(p):
 stages=p['milestones']
 rules=p['executionPolicy']
 check(rules['initialMilestone']=='MS1' and rules['oneMilestonePerAssignment'] is True and rules['decisionRole']=='Product owner' and rules['requiresPriorDecision']=='ACCEPT' and rules['stopAfterSubmission'] is True,'assignment policy')
 check([a['id'] for a in stages]==['MS1','MS2','MS3'],'owner decisions')
 check([a['requiresAccepted'] for a in stages]==[[],['MS1'],['MS2']],'predecessor not accepted')
 check([a['checkpoint'] for a in stages]==['U03','N06','L04'],'wrong submission')
 check([len(a['tasks']) for a in stages]==[32,6,2],'task counts')
 check([a['migrations'] for a in stages]==[[f'{i:03}' for i in range(1,8)],['008'],[]],'database boundary')
 check([a['slices'] for a in stages]==[[x['id'] for x in p['slices'][:8]],['G1'],['G2']],'slice boundary')
 check(all(a['ownerDecision']=='PENDING' for a in stages),'premature sign-off')
 check([i for a in stages for i in a['tasks']]==[t['id'] for t in p['tasks']],'task partition')
 check([len(a['acceptanceChecks']) for a in stages]==[14,8,5],'group counts')
 check([len(a['newCases']) for a in stages]==[22,7,1],'case allocation')
 check([len(a['cumulativeCases']) for a in stages]==[22,29,30],'regression coverage')
 prerequisites(p)
def run():
 p=json.loads(read('plans/Build_Order.json'))
 policy(p)
 count = 0
 def must_reject(label, validator, *args):
  nonlocal count
  try:validator(*args)
  except ValueError:
   count += 1
   return
  raise ValueError('accepted invalid plan or template: ' + label)
 def negative(edit):
  change=copy.deepcopy(p);edit(change)
  must_reject('mutated policy',policy,change)
 negative(lambda t:t['milestones'][1].update(requiresAccepted=[]))
 negative(lambda t:t['milestones'][0].update(ownerDecision='ACCEPT'))
 negative(lambda t:t['milestones'][0].update(checkpoint='U01'))
 negative(lambda t:t['milestones'][2]['cumulativeCases'].pop())
 negative(lambda t:t['milestones'][1]['tasks'].append('U03'))
 negative(lambda t:t['executionPolicy'].update(oneMilestonePerAssignment=False))
 negative(lambda t:t.update(mvpCandidate='U02'))
 for name, parent in [('K01','A02'),('K01','A03'),('T01','A02'),('T01','A03'),
                      ('C02','C01'),('C04','C02'),('H01','D03'),('H01','T01'),
                      ('B01','H01'),('U01','N05'),('U02','U01')]:
  changed = copy.deepcopy(p)
  next(t for t in changed['tasks'] if t['id'] == name)['requires'].remove(parent)
  must_reject(name+' without '+parent,policy,changed)
 # Keep the immediate edges of C02, H01 and U01, but remove an ancestor.
 for name, parents in [('C01',['A04']),('N03',['C04']),('W03',['W01'])]:
  changed = copy.deepcopy(p)
  next(t for t in changed['tasks'] if t['id'] == name)['requires'] = parents
  must_reject(name+' weakened chain',policy,changed)
 tasks = p['tasks']
 exported = [{k:v for k,v in t.items() if k != 'status'}
             | {'requires':' '.join(t['requires'])} for t in tasks]
 check(exported == rows('plans/Tasks.csv'),'task CSV prerequisites, proof or scope')
 receipts = rows('plans/Evidence.csv')
 receipt_scope(tasks,receipts,'full handoff')
 must_reject('truncated global receipts',receipt_scope,tasks,receipts[:-1],'full handoff')
 must_reject('duplicate replacing a receipt',receipt_scope,tasks,
             receipts[:-1]+[receipts[0]],'full handoff')
 seen=[];cases=[];groups=[]
 html=read('index.html')
 topics=json.JSONDecoder().raw_decode(html.split('const pages=',1)[1])[0]
 check(all(k in topics for k in ['Milestones','MVP walkthrough']),'standalone guide')
 for a in p['milestones']:
  m=a['id'];folder=Path(a['directory']);ids=a['tasks']
  check(folder==Path('milestones')/m,m+' directory')
  check(ids==[i for s in p['slices'] if s['id'] in a['slices'] for i in s['tasks']],m+' assignment')
  check(ids[-1]==a['checkpoint'],m+' stop')
  for f,k in [('Tasks.csv','id'),('Evidence.csv','task'),('NL_Acceptance.csv','task')]:
   projected=[r for r in rows('plans/'+f) if r[k] in ids]
   check(projected==rows(folder/f),m+' '+f)
  cases.extend(a['newCases'])
  check([r['id'] for r in rows(folder/'NL_Acceptance.csv')]==a['newCases'] and cases==a['cumulativeCases'],m+' language regression')
  checklist=rows(folder/'Acceptance.csv')
  check([g['id'] for g in checklist]==a['acceptanceChecks'],m+' group IDs')
  check({i for g in checklist for i in g['tasks'].split()}==set(ids),m+' case coverage')
  plan=read(folder/'PLAN.md');topic=topics[m+' plan']
  assigned = [t for t in tasks if t['id'] in ids]
  task_cards(plan,assigned,m)
  local = rows(folder/'Evidence.csv')
  receipt_scope(assigned,local,m)
  must_reject(m+' shortened task receipts',receipt_scope,assigned,local[:-1],m)
  if m == 'MS1':
   tech = assigned[:30]
   receipt_scope(tech,local[:30],'U01')
   trace = rows(folder/'TraceEvidence.csv')
   technical_scope(tech,trace)
   must_reject('missing U01 freeze receipt',receipt_scope,tech,local[:29],'U01')
   stale = copy.deepcopy(trace)
   next(r for r in stale if r['id'] == 'NATIVE/FREEZE')['task'] = 'N05'
   must_reject('wrong freeze ownership',technical_scope,tech,stale)
   for label, source, target in [
    ('missing runtime on K01','**Prerequisites** — A02 + A03.', '**Prerequisites** — A02.'),
    ('wrong U01 proof',f"`{tech[-1]['proof']}`",f"`{tech[0]['proof']}`")
   ]:
    bad = plan.replace(source,target,1)
    check(plan != bad,'missing negative fixture '+label)
    must_reject(label,task_cards,bad,assigned,m)
  for g in checklist:
   check(g['id'] in plan and g['id'] in topic and g['cases'] in plan and all(g[k] and g[k] in plan for k in ('action','expected','requiredEvidence')),g['id'])
   check(g['status']=='unverified' and not any(g[k] for k in ('actual','buildSha256','evidenceRef','reviewer','defectRef')),g['id']+' result')
   groups.append(g['id'])
  form=read(folder/'Decision.md')
  check(form.startswith('# '+m+' · Owner decision') and 'PENDING' in form and form.count('- [ ]')==4 and '- [x]' not in form,m+' blank decision')
  seen.extend(ids)
 check(len(set(groups))==len(groups)==27 and len(set(seen))==40 and len(set(cases))==30,'total coverage')
 print(f'PASS · 3 milestone plans, 40 task cards, 30 technical tasks through U01, 27 acceptance groups, 22/29/30 cumulative language cases, {count} negative plan and template checks')
if __name__=='__main__':run()

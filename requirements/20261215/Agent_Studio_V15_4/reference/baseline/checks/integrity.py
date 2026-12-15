"""Run with Python 3.12 after extraction."""
import hashlib, json, csv, re
from pathlib import Path
root=Path(__file__).resolve().parent.parent
v=root/'V13'
def require(ok,detail):
 if not ok:raise ValueError(detail)
def sha(b):return hashlib.sha256(b).hexdigest()
def rows(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
manifest=(root/'SHA256SUMS.txt').read_text(encoding='utf8').splitlines()
names=set()
for line in manifest:
 h,name=line.split('  ',1)
 p=root/name
 require(name not in names and p.resolve().is_relative_to(root) and p.is_file(),name)
 require(sha(p.read_bytes())==h,name)
 names.add(name)
require(sha(('\n'.join(sorted(names))+'\n').encode('utf-8'))=='90371e090e23c27aec783125924aa0560e19ce1ff1389f79e56969346483171b','Incomplete or unexpected file inventory')
require(sum(path.startswith('checks/tests/') and path.endswith('.test.cjs') for path in names)==17,'Studio suite count')

raw=(root/'pages/data.js').read_text(encoding='utf8')
data=json.loads(raw.split('=',1)[1].strip().removesuffix(';'))
demos=data['labs']
items=[*demos.values(),*data['points'],*data['cases']]
guide={i['id']:i for i in items}
r=rows(root/'Coverage.csv')
require(len(r)==len(items)==len(guide)==520 and {i['ID'] for i in r}==set(guide),'Guide inventory')
require((len(demos),len(data['points']),len(data['cases']))==(60,188,272),'Guide categories')
table={a['ID']:a for a in r}
for row in r:
 key=row['ID'];item=guide[key]
 require(row['Other example pages']==','.join(map(str,item.get('alsoPages',[]))),key)
 require(row['File']=='pages/'+key+'.html' and row['File'] in names,key)
 require('data-page="'+key+'"' in (root/row['File']).read_text(encoding='utf8'),key)
 require(item['page']==int(row['PDF page']) and 4<=item['page']<=87,key)
 require(row['Worked example page']==str(item.get('workedPage','')),key)
 require(row['Private URL'].endswith('/'+key+'.html'),key)
 lab=item.get('exercise',demos[item['key']])
 require(row['Preset']==lab['choices'][item['start']][0],key)
rows266=rows(v/'acceptance/Coverage.csv')
require(len(rows266)==266 and {i['case_id'] for i in rows266}=={i['id'] for i in items if i['page']>74},'Case inventory')
for row in rows266:
 key=row['case_id'];i=guide[key]
 require(i['page']==int(row['guide_page']) and i['expected']==row['expected'] and i['desc']==row['scenario'],key)
 require(row['preset']==table[key]['Preset'] and row['product_status']=='unverified',key)
 require(row['related_demo']==table[key]['Illustration'] and row['demo_page']==table[key]['Illustration page'],key)
 require((v/'acceptance'/row['html']).resolve()==(root/table[key]['File']).resolve(),key)
 line=(v/row['source']).read_text(encoding='utf8').splitlines()[int(row['source_line'])-1]
 require(re.search(r'\b'+re.escape(key)+r'\b',line),key)
for stage in json.loads((v/'Build_Order.json').read_text(encoding='utf8'))['stages']:
 for file in stage['handoffInputs']:require((v/file).exists(),file)
b=(v/'fixtures/skill/sample/SKILL.md').read_bytes()
require(len(b)==69 and b[61:66]==b'draft','E25 source')
for source in (b,b[:61]+b'final'+b[66:]):require(sha(source) in guide['E25']['expected'],'E25 digest')
require((v/'fixtures/skill/sample/assets/x.bin').read_bytes()==bytes((0,255)),'E25 asset')
print(len(names),'file checksums verified. All 520 IDs, 266 case mappings, handoff paths and E25 digests passed.')


import sys
sys.path.insert(0,str(v/'reference'))
from example import export,fixture
db=fixture()
try:
 require(data['recording']==export(db),'Embedded recording differs from reference')
finally:db.close()
require(len(data['recording']['event'])==199,'Synthetic event count')
for i in items:
 if 'expected' in i:require(len(i.get('exercise',{}).get('choices',[]))>=2,i['id'])
for f in ('guide.js','data.js'):
 require((root/'pages'/f).read_text(encoding='utf8') in (root/'index.html').read_text(encoding='utf8'),f)
print('The embedded recording matches a fresh reference export. All 266 cases and six joint gates have dedicated exercises.')

for n,count in [(88,7),(89,6),(90,7),(91,6),(92,6)]:
 require(sum(i.get('workedPage')==n for i in items)==count,'Worked example '+str(n))
require(len(data['recording']['round_instance'])==len(data['recording']['round_close'])==18,'Round inventory')
print('All 32 primary example references and 18 Round pairs verified.')

prd=(v/'Product_Requirements.md').read_text(encoding='utf8')
for point in data['points']:
 require(point['desc'] in prd and '../pages/'+point['id']+'.html' in prd,point['id'])
record=data['recording']
vals={a['version_id']:a for a in record['value_version']}
require(len(vals)==74 and len(record['lineage'])==len(record['input_edge'])==86,'trace size')
for edge in record['lineage']:
 a=vals[edge['version_id']]
 require(a['producer_op']==edge['producer_op'] and a['output_port']==edge['output_port'] and a['published']==edge['published'],'output '+str(edge))
 require(any(e['consumer_op']==edge['producer_op'] and e['source_version']==edge['source_version'] and e['input_port']==edge['input_port'] and e['member']==edge['member'] and vals[e['source_version']]['published']<=e['bound']<=a['published'] for e in record['input_edge']),'read '+str(edge))
print('188 requirement descriptions, 74 values and 86 port derivations verified.')

config=json.loads((v/'Build_Order.json').read_text(encoding='utf8'))
stages=config['stages']
require(config['release']=='V13.0' and config['applicationAcceptance']=='unverified','Release claim')
require([st['id'] for st in stages]==['M'+str(n) for n in range(7)],'Stage order')
require([st['databaseSteps'] for st in stages]==[['001','002'],['003','004'],['005'],['006'],['007'],['008'],[]],'Migration order')
for n,st in enumerate(stages):
 require(st['requires']==([] if not n else ['M'+str(n-1)]),st['id'])
 require(st['status']==('to_implement' if n else 'diagnostic_verified_linux'),st['id'])
require(sorted(card for st in stages for card in st['workCards'])==['W%02d'%n for n in range(1,23)],'Card ownership')
require(all('tools/check_regression%d.py'%n in stages[0]['handoffInputs'] for n in range(17,21)),'Foundation inputs')
m=rows(v/'acceptance/Execution_Matrix.csv')
sources=rows(v/'acceptance/Cases.csv')
byid={r['case_id']:r for r in sources}
require(len(byid)==len(sources)==266 and len(m)==len({r['id'] for r in m})==272,'Source inventory')
pilot=set((v/'acceptance/M1.txt').read_text(encoding='utf-8-sig').splitlines())
require(len(pilot)==42 and {r['id'] for r in m if r['scope'].startswith('Pilot-42')}==pilot,'Pilot scope')
require({r['id'] for r in m}==set(byid)|{'G%d'%n for n in range(1,7)},'Gate inventory')
skillmap={}
for num,ln in enumerate((v/'modules/03-Skills.md').read_text(encoding='utf-8').splitlines(),1):
 cells=[f.strip() for f in ln.strip('|').split('|')]
 if len(cells)==3 and re.match(r'^E[0-9]{2}($|,)',cells[1]):
  for skillkey in cells[1].split(', '):
   require(skillkey not in skillmap,skillkey)
   skillmap[skillkey]='modules/03-Skills.md section 8.1, line %d · %s. %s'%(num,cells[0],cells[2])
require(set(skillmap)=={'E%02d'%n for n in range(1,31)},'Skill scope table')
for r in m:
 key=r['id'];i=guide[key];c=i['contract']
 require(r['product_status']=='unverified' and r['scope']==i['scope'] and r['source']==i['source'],key)
 require((v/'acceptance'/r['guide']).resolve()==(root/table[key]['File']).resolve(),key)
 require(c=={k:(int(val) if k=='line' else val) for k,val in r.items() if k not in ('id','guide','product_status')},key)
 lines=(v/c['source']).read_text(encoding='utf8').splitlines()
 line=lines[c['line']-1]
 cells=[z.strip() for z in line.strip('|').split('|')]
 if key in byid:
  s=byid[key]
  require((c['module'],c['source'],str(c['line']),c['procedure'])==(s['module'],s['source'],s['line'],s['scenario']),key)
  if key=='CFG-02':
   require(line.startswith('**CFG-02 · '+c['procedure']+'**') and c['proof']==lines[c['line']+8],key)
  else:
   require(cells[:2]==[key,c['procedure']],key)
   if len(cells)==3:require(c['proof']==cells[2],key)
   else:require(len(cells)==2 and c['source']=='acceptance/Skills.md' and c['proof']==skillmap[key]+' Expected observation. '+i['expected'],key)
 else:
  require(cells[0].startswith(key+' / ') and cells[1:]==[c['module'],c['proof'],c['procedure']],key)
for code,obj in data['profileSamples'].items():
 isoutput=code in ('A','B')
 raw=json.loads((v/'fixtures/profile'/((('expected-' if isoutput else 'input-')+code)+'.json')).read_text(encoding='utf8'))
 expected={k:raw[k] for k in ('agentInput','terminalOutput')} if isoutput else {'goalUs':raw['goalUs'],'profile':{k:raw['profile'][k] for k in ('latencyUs','counters')}}
 require(obj==expected,code)
require(set(data['profileSamples'])=={'A','B','initial','expanded','reordered'},'Profiles')
print('Verified all 272 procedures, source positions and acceptance rules, seven stages, 22 work cards and Profile samples.')


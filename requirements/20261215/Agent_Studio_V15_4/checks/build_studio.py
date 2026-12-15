"""Rebuild the standalone teaching workbench. Requires Pandoc plus the reference tree."""
from pathlib import Path
import json,re,subprocess,html
D=Path(__file__).resolve().parents[1]
def read(path):return (D/path).read_text(encoding='utf-8')
def load(path):return json.loads(read(path))
def js(o):return json.dumps(o,ensure_ascii=True,separators=(',',':')).replace('<',r'\u003c')
def render(text):
 data=subprocess.run(['pandoc','-f','gfm','-t','html5','--no-highlight','--wrap=none'],input=text,encoding='utf-8',stdout=subprocess.PIPE,check=True).stdout
 # The standalone reader lists the source filename when a link lives in the extracted bundle.
 return re.sub(r'<a href="([^"]+)">(.*?)</a>',lambda m:'<span title="In the ZIP · '+html.escape(m[1])+'">'+m[2]+'</span>',data,flags=re.S)
def page(p):
 group,title,sub,cols,rows,*rest=p
 x='<div class="group">'+group+'</div><h1>'+title+'</h1><p>'+sub+'</p><table><thead><tr>'+''.join('<th>'+v+'</th>' for v in cols)+'</tr></thead><tbody>'
 for row in rows:x+='<tr>'+''.join('<td>'+v+'</td>' for v in row)+'</tr>'
 x+='</tbody></table>'
 for h,s in rest[:3]:x+='<h3>'+h+'</h3><p>'+s+'</p>'
 return x
pages=load('plans/guide.json')
topics={str(i+1)+' · '+p[1]:page(p) for i,p in enumerate(pages)}
import build_map
topics['Try input']='<div data-practice-input></div>'
topics['MS1 rehearsal']='<div data-ms1-rehearsal></div>'
topics['Coverage explorer']=build_map.content()
for name,src in [('Component editors','Component_Editors'),('Historical fork','Historical_Fork'),('Usage','Usage'),('Traceability','Traceability'),('Evidence review','Evidence_Review'),('Evaluation','Evaluation')]:
 topics[name]=render(read('docs/'+src+'.md'))
topics['Milestones']=render(read('docs/Milestones.md'))
for ms in ['MS1','MS2','MS3']:
 topics[ms+' plan']=render(read('milestones/'+ms+'/PLAN.md'))
topics['MVP walkthrough']=render(read('docs/MVP_Walkthrough.md'))
topics['Language']=render(read('docs/Natural_Language.md'))
topics['Design Time']=render(read('docs/Design_Time.md'))
topics['NL cases']=render(read('docs/NL_Acceptance.md'))
topics['Practice']=render(read('docs/Practice.md'))
for f,token in [('Wiki','## Separate local rehearsal'),('Performance','## Local rehearsal')]:
 src=read('docs/'+f+'.md')
 i=src.index(token)
 topics[f+' practice']=render(src[i:])
 topics[f+' product']=render(src[:i])
for name in ['Designer','Runtime','Implementation','Author trial','Legacy Map']:
 topics[name]=render(read('docs/'+name.title().replace(' ','_')+'.md'))
data={k:load('examples/'+k+'.json') for k in ['wiki','performance']}
s=read('reference/index.html')
def sub(a,b):
 global s
 assert s.count(a)==1,(a,s.count(a))
 s=s.replace(a,b)
sub('Agent Studio · Designer &amp; Debugger','Agent Studio V15.4 · Authoring guide')
# The graph-lab/1 draft format is unchanged. Keep previously saved local projects accessible.
sub('agentstudio.workbench.v1','agentstudio.practice.v153')
sub('class="version">14','class="version">15.4 · Practice')
sub("B('examples','Examples'", "B('guide','Guide','guideButton','','Open or close the field guide')+B('examples','Examples'")
sub("case 'examples':modal", "case 'guide':window.readStudioGuide();break;\n case 'examples':modal")
sub("[['batch','Batch processing'","[['wiki','Wiki practice','Investigate a disputed citation and a writer repair.'],['performance','Performance practice','Rerank two plans using editable observations.'],['batch','Batch processing'")
sub("const storage='agentstudio.practice.v153'", "Object.assign(globalThis.WorkbenchExamples,"+js(data)+");\nconst storage='agentstudio.practice.v153'")
sub('function launch(step=',read('checks/input_bridge.js')+'\nfunction launch(step=')
sub('const header=panel(\'Run \'+r.num+\' · revision \'+r.rev,row(', "const header=panel('Run '+r.num+' · revision '+r.rev,(r.inputTrial?cap('Run Time input')+pre(r.inputTrial):'')+row(")
sub('download({project:run.project,number:run.num,','download({project:run.project,inputTrial:run.inputTrial,number:run.num,')
sub('</head>','''<style>
header .guideButton{background:#b7f5d9;color:#0f4639;font-weight:650}
header .guideButton:hover{background:#d3fff0;color:#123542}
header{overflow-x:auto;scrollbar-width:thin;white-space:nowrap}
@media(max-width:1140px){header small{display:none}}header select{flex:0 1 24vw;min-width:100px}
header button{flex-shrink:0}
@media (max-width:780px){header .version{display:none}}
#reader15{position:fixed;bottom:0;left:0;right:0;z-index:30;height:var(--dock15);background:white;border-top:2px solid #1b896e;box-shadow:0 -4px 18px #162d4812}
body.withGuide #desk{height:calc(100dvh - 103px - var(--dock15));overflow:hidden}
body.withGuide #dock{height:min(16vh,130px)}
body.withGuide #view{min-height:50px}
@media(max-height:610px){body.withGuide #desk{height:calc(100dvh - 93px - var(--dock15))}}
</style></head>''')
client=r"""
(function(){
const pages=TOPICS, pairs=PAIRLIST;
const h=document.getElementById('reader15'),d=h.attachShadow({mode:'open'});
d.innerHTML='<style>:host{font:15px/1.56 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;color:#203654}.toolbar{display:flex;align-items:center;gap:9px;padding:8px 16px;background:#edf5f6;white-space:nowrap;overflow:auto;border-bottom:1px solid #dae6ee}button,select{font:inherit;font-size:14px;padding:5px 10px;background:#fff;color:#203654;border:1px solid #c7d3df;border-radius:5px;cursor:pointer}select{max-width:45vw;min-width:120px}button:hover{background:#dfedee}button:disabled{opacity:.4;cursor:default}.body{overflow:auto;height:calc(100% - 53px)}article{margin:auto;max-width:1020px;padding:20px 24px 55px}h1{font-size:25px;line-height:1.24;margin:6px 0 12px}h2{font-size:21px}h3{font-size:17px;margin:16px 0 5px}p{margin:5px 0 12px}table{width:100%;border-collapse:collapse;font-size:14px;margin:14px 0}th,td{border:1px solid #d9e3ed;vertical-align:top;padding:7px 10px;text-align:left;overflow-wrap:anywhere}th{color:#fff;background:#183356}code{background:#eff5fa;font:13px/1.5 monospace;overflow-wrap:anywhere}pre{background:#eff5fa;padding:13px;overflow:auto;white-space:pre-wrap}.group,b{color:#006855}.group{font-size:12px;font-weight:bold;letter-spacing:1px;text-transform:uppercase}li{margin:6px 0}.grow{flex:1}@media(max-width:820px){.toolbar>b{display:none}article{padding:12px 14px 52px}}</style><div class="toolbar"><b>Field guide</b><select aria-label="Reading topic"></select><button id="prev">Prev</button><button id="next">Next</button><button id="detail">Details</button><button id="tryInput">Try input</button><button id="demo153">MS1 rehearsal</button><button id="map153">Coverage</button><span class="grow"></span><button id="size">Expand</button><button id="hide">Close</button></div><div class="body" tabindex="0"><article></article></div>';
const $=x=>d.querySelector(x),s=$('select');
for(const label of Object.keys(pages))s.add(new Option(label,label));
const at={};let old='',large=false;
function show(){
 if(old)at[old]=$('.body').scrollTop;
 old=s.value;$('article').innerHTML=pages[s.value];
 const trial=$('[data-practice-input]');if(trial)mountInputTrial(trial,window.practiceInput);
 const slot=$('[data-ms1-rehearsal]');if(slot)mountRehearsal(slot);
 const map=$('.fm153');if(map)initMap(map);
 $('.body').scrollTop=at[old]||0;
 $('#prev').disabled=s.selectedIndex===0;$('#next').disabled=s.selectedIndex===s.length-1;
 $('#detail').style.display=s.selectedIndex<pairs.length?'':'none'
}
function open(on){h.hidden=!on;document.body.classList.toggle('withGuide',on);document.body.style.setProperty('--dock15',large?'78dvh':'39dvh');$('#size').textContent=large?'Shrink':'Expand';window.dispatchEvent(new Event('resize'))}
function jump153(label){s.value=label;show();large=true;open(true);$('.body').scrollTop=0;}
$('#tryInput').onclick=()=>jump153('Try input');
$('#demo153').onclick=()=>jump153('MS1 rehearsal');
$('#map153').onclick=()=>jump153('Coverage explorer');
s.onchange=show;$('#prev').onclick=()=>{s.selectedIndex--;show()};$('#next').onclick=()=>{s.selectedIndex++;show()};
$('#detail').onclick=()=>{s.value=pairs[s.selectedIndex];show()};$('#size').onclick=()=>{large=!large;open(true)};
$('#hide').onclick=()=>{open(false);document.querySelector('.guideButton').focus()};
d.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape')open(false)});
window.readStudioGuide=()=>{open(h.hidden);if(!h.hidden)s.focus()};
show();
})();
"""
client=client.replace('TOPICS',js(topics)).replace('PAIRLIST',js([p[-1] for p in pages]))
client=client.replace('function show(){',build_map.SCRIPT+read('checks/input_panel.js')+'\n'+read('checks/rehearsal.js')+'\nfunction show(){',1)
assert all(p[-1] in topics for p in pages)
sub('</body>','<div id="reader15" hidden></div><script>'+client+'</script></body>')
(D/'index.html').write_text(s,encoding='utf-8')
print('Built one offline workbench with',len(topics),'guide topics.')


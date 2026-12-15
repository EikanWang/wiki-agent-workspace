"""Render an offline, non-authorizing index from the three trace registers."""
import csv,html
from pathlib import Path
D=Path(__file__).resolve().parents[1]
def rows(name):
 with (D/'trace'/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
e=html.escape
def content():
 cards=[];source=rows('Requirements.csv');checks=rows('Verification.csv')
 for item in rows('Features.csv'):
  fid=item['id'];ms=item['firstDue'];cc=[x for x in checks if x['feature']==fid];refs=[x for x in source if fid in x['features'].split()]
  summary=''.join('<div><b>'+e(x['id'])+'</b> · '+e(x['title'])+'</div>' for x in refs)
  entries=''.join('<section><b>'+e(x['id'])+'</b> <small>'+e(x['rule'])+' · '+e(x['scope'])+'</small><p>'+e(x['action'])+'</p><p><strong>Expected</strong> &nbsp;'+e(x['expected'])+'</p><code>'+e(x['source'])+'</code></section>' for x in cc)
  cards.append(f"""<details data-s="{ms}"><summary><span class="due">{ms}</span>{e(item['title'])} <span class="k">{fid} · {item['task']} · {item['group']} · {len(cc)} checks</span></summary><div class="inside"><strong>{e(item['owner'])}</strong> · {e(item['criterion'])}<p><code>{e(item['contract'])}</code></p>
  <div class="refs">{summary}</div>{entries}</div></details>""")
 return """<div class="fm153">
<style>
.fm153{color:#193854;font:15px/1.5 system-ui,sans-serif;overflow-wrap:anywhere;container-type:inline-size}
.fm153 *{box-sizing:border-box}.fm153 .intro{background:#132f49;color:white;padding:24px 26px 20px;border-radius:12px 12px 0 0}
.fm153 h1{font-size:29px;line-height:1.14;margin:8px 0 14px;color:white;letter-spacing:-.6px}
.fm153 .intro p{max-width:820px;margin:5px 0;color:#d2e8f8}
.fm153 .intro b{color:#80e4c9;letter-spacing:1.3px;font-size:12px}
.fm153 .bar{background:#e5f2f2;display:flex;align-items:center;gap:9px;flex-wrap:wrap;padding:15px 18px;position:sticky;top:0;z-index:2}
.fm153 input,.fm153 button,.fm153 select{color:#1a4260;background:white;font:inherit;border:1px solid #bccfd4;padding:9px 12px;max-width:100%;border-radius:7px}
.fm153 input{flex:1;min-width:min(270px,100%)}.fm153 button{background:#126d5c;color:white;cursor:pointer}
.fm153 output{font-size:13px;font-weight:bold;min-width:98px;color:#096553}
.fm153 details{background:white;border-bottom:1px solid #d8e4ea}
.fm153 details[hidden]{display:none}
.fm153 summary{cursor:pointer;font-weight:660;padding:16px 18px}.fm153 summary:hover,.fm153 details[open] summary{background:#edf6fc}
.fm153 .k{font-size:13px;float:right;color:#52687e;font-weight:500;padding-top:2px}
.fm153 .due{color:#146752;background:#daf3ea;padding:4px 8px;font-weight:bold;font-size:12px;border-radius:5px;margin:0 12px}
.fm153 [data-s="MS2"] .due{background:#e5ecff;color:#2a4f9d}.fm153 [data-s="MS3"] .due{background:#f8e8cd;color:#825017}.fm153 [data-s="LAB"] .due{color:#674887;background:#ece4fd}
.fm153 .inside{padding:12px 28px 22px}.fm153 section{border-top:1px solid #dae5ee;padding:14px 0}
.fm153 section b,.fm153 .refs b{color:#006d5a}.fm153 small,.fm153 code{font-size:13px;color:#50647b;white-space:normal}
.fm153 .refs{background:#f3f8fc;padding:14px 16px;border-radius:6px;margin-bottom:12px}.fm153 p{margin:6px 0 9px}
@container(max-width:740px){.fm153 .k{float:none;display:block}.fm153 .bar{position:static}.fm153 summary{padding:12px}.fm153 .inside{padding:9px 16px}}
@media print{.fm153 .bar{display:none}.fm153 section{break-inside:avoid}}
</style>
<div class="intro"><b>AGENT STUDIO &nbsp; / &nbsp; V15.4 &nbsp; / &nbsp; DELIVERY</b>
<h1>From a requirement to its acceptance test</h1>
<p>Choose a capability to see its owner, source requirements, task, first due group and observations. Later milestones repeat all earlier checks. No product result has been certified.</p>
<p>Search a task such as H01, an original ID such as DBG-03 or a requirement such as R32-02. Search returns the whole matching feature. The three LAB rows remain research.</p></div>
<div class="bar"><input type="search" aria-label="Search all coverage" placeholder="Feature, task, case, source or behavior"><select aria-label="First due milestone"><option value="">All stages</option><option>MS1</option><option>MS2</option><option>MS3</option><option>LAB</option></select><button type="button">Reset</button><output aria-live="polite">60 features</output></div>
""" + '\n'.join(cards) +'</div>'
SCRIPT="""
function initMap(root){
 const cards=Array.from(root.querySelectorAll('details')),values=cards.map(c=>c.textContent.toLowerCase()),q=root.querySelector('input'),m=root.querySelector('select'),out=root.querySelector('output');
 function apply(){
  const s=q.value.toLowerCase().trim();let n=0;
  cards.forEach((c,i)=>{c.hidden=!!((m.value&&c.dataset.s!==m.value)||!values[i].includes(s));if(!c.hidden)n++});
  out.textContent=n+' / '+cards.length+' features';
 }
 q.oninput=apply;m.onchange=apply;root.querySelector('button').onclick=()=>{q.value='';m.value='';cards.forEach(c=>c.open=false);apply();q.focus()};apply();
}
"""
if __name__=='__main__':
 (D/'Feature_Map.html').write_text('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent Studio | Feature map</title><body style="max-width:1080px;margin:20px auto;padding:0 14px;background:#f3f6fa">'+content()+'<script>'+SCRIPT+'initMap(document.querySelector(".fm153"))</script></body></html>',encoding='utf-8')


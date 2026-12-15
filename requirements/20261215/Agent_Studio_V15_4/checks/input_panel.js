function mountInputTrial(root,api){
 root.innerHTML='<style>.trial154 {background:#f0f7fa;border:1px solid #c0dbe5;border-radius:12px;padding:18px}.trial154 .line {display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0}.trial154 input {flex:1;min-width:150px;max-width:100%;padding:10px;font:inherit;border:1px solid #95acbb;border-radius:6px}.trial154 button:enabled.primary {background:#07594c;color:white}.trial154 output{display:block;overflow-wrap:anywhere;white-space:pre-line;margin:10px 0}.trial154 .trace{border-left:3px solid #428471;padding-left:12px;color:#0b5749}.trial154 select{padding:8px}</style>'+
 '<div class="group">Practice on the current canvas</div><h1>One input, two different changes</h1><p>Start with New or an existing design. Choose a numeric field on its root and enter an integer. Run Time overrides that value in one execution. Design Time changes the default only after Apply. Check the canvas with Shrink or Close.</p>'+
 '<section class="trial154"><div class="line"><button data-ti="sync">Refresh target</button><b data-ti="target"></b></div>'+
 '<div class="line"><label>Mode <select data-ti="mode"><option value="run">Run Time</option><option value="design">Design Time</option></select></label><label>Input field <select data-ti="field"></select></label></div>'+
 '<div class="line"><input aria-label="Practice message or clarification" autocomplete="off" maxlength="120" data-ti="text"><button data-ti="send">Review message</button></div>'+
 '<output aria-live="polite" data-ti="status"></output><div class="line"><button class="primary" data-ti="confirm" disabled>Run once</button><button data-ti="discard">Discard</button></div>'+
 '<output class="trace" data-ti="trace"></output></section>'+
 '<h3>Try the same value twice</h3><p>On a new project, send “Run this graph” without a number. Answer “17” and confirm. In Design the original default remains 1. Refresh the target. In Design Time send “Set the default to 17”. Inspect the proposed change and Apply. Check the new default, then Undo.</p>'+
 '<p>This local exercise accepts one short English request and one integer between −1,000,000 and 1,000,000. It uses the same graph, run history and undo stack. It has no model or durable inbox. Changing target, mode or field discards a pending request. Leaving this topic resets the panel.</p>';
 const by=name=>root.querySelector('[data-ti="'+name+'"]');
 const text=by('text'),status=by('status'),mode=by('mode'),field=by('field'),send=by('send'),ok=by('confirm');
 let base,waiting=false,pending=null,first='';
 function clear(){
  waiting=false;pending=null;first='';ok.disabled=true;text.value='';
  ok.textContent=mode.value==='run'?'Run once':'Apply to draft';
  text.placeholder=mode.value==='run'?'Run with 17':'Set the default to 17';
  by('trace').textContent='';
  const missing=!Object.hasOwn(base.fields,field.value);
  send.disabled=text.disabled=base.busy||base.invalid||missing;
  status.textContent=base.busy?'Choose Design on the canvas, then Refresh target.':
   base.invalid?'Fix the canvas validation issues and refresh.':missing?'Select a graph with a numeric root input. Try New.':
   'Current default is '+base.fields[field.value]+'. '+(mode.value==='run'?'One run only.':'Review a draft change.');
 }
 function refresh(){
  base=api.view();by('target').textContent=base.project+' · project '+(base.slot+1)+' · draft v'+base.revision+' · '+base.root+' / '+(base.node||'Input');
  field.replaceChildren();for(const k of Object.keys(base.fields))field.add(new Option(k,k));clear();
 }
 by('sync').onclick=refresh;mode.onchange=field.onchange=by('discard').onclick=clear;
 text.oninput=()=>{pending=null;ok.disabled=true;by('trace').textContent='';if(!waiting)status.textContent='Review this message to continue.'};
 text.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();send.click()}};
 send.onclick=()=>{
  if(send.disabled)return;
  const raw=text.value.trim(),m=mode.value;
  pending=null;ok.disabled=true;
  if(!raw){status.textContent='Enter a message.';return}
  const ask=m==='run'?/^run(?: this graph)?[.!]?$/i:/^set (?:the )?default[.!]?$/i;
  if(!waiting&&ask.test(raw)){
   waiting=true;first=raw;text.value='';text.placeholder='17';
   status.textContent='What integer should I use for '+field.value+'? One reply is allowed. No draft change or run yet.';
   by('trace').textContent='1 · '+raw+'\n2 · Waiting for a value';text.focus();return
  }
  const rule=waiting?/^(-?\d{1,7})[.!]?$/:m==='run'?/^(?:run(?: this graph)? with|use) (-?\d{1,7})[.!]?$/i:/^(?:set|change) (?:the )?default to (-?\d{1,7})[.!]?$/i;
  const match=rule.exec(raw);
  if(!match||Math.abs(Number(match[1]))>1000000){
   const tried=waiting;clear();status.textContent=tried?'Reply rejected. The question is closed. Start a new request.':'Unsupported in this mode. Try “'+text.placeholder+'”. No action taken.';return
  }
  const value=Number(match[1]),messages=waiting?[first,raw]:[raw];
  waiting=false;first='';text.value='';text.placeholder=m==='run'?'Run with 17':'Set the default to 17';
  if(m==='design'&&base.fields[field.value]===value){status.textContent='This is already the default. No change.';by('trace').textContent='';return}
  pending={mode:m,field:field.value,value,messages};
  status.textContent=(m==='run'?'Run override · ':'Proposed draft edit · ')+field.value+'  '+base.fields[field.value]+' → '+value+'. Awaiting confirmation.';
  by('trace').textContent=messages.join('  /  ')+' → validated input. No run or edit yet.';ok.disabled=false;
 };
 ok.onclick=()=>{
  if(!pending||ok.disabled)return;
  const req=pending;pending=null;ok.disabled=true;
  try{
   if(req.mode!==mode.value||req.field!==field.value)throw Error('Target changed. Review again.');
   const receipt=api.submit(base,req.mode,req.field,req.value,req.messages);
   refresh();by('trace').textContent=req.messages.join('  /  ')+' → '+req.field+' = '+req.value+'\n'+receipt;
  }catch(e){clear();status.textContent=e.message}
 };
 refresh();
}

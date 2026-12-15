// Local Guide exercise. The host supplies a single empty element in its shadow root.
function mountRehearsal(root) {
  root.innerHTML = `
    <style>
    .rh {color:#183655;font:14px/1.48 system-ui,sans-serif;overflow-wrap:anywhere;container-type:inline-size}
    .rh * {box-sizing:border-box}
    .rh .rh-head,.rh .rh-bar {display:flex;gap:9px;align-items:center;flex-wrap:wrap}
    .rh .rh-head {justify-content:space-between;margin-bottom:8px}
    .rh .rh-tag {color:#006956;font-size:12px;font-weight:700;letter-spacing:1.1px}
    .rh h1 {font-size:23px;margin:0 0 6px}
    .rh h2 {font-size:16px;line-height:1.25;margin:0 0 7px}
    .rh .rh-row {display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}
    .rh .rh-box {border:1px solid #c8d7e1;border-radius:9px;padding:13px;min-width:0}
    .rh .rh-box>p:last-child {margin-bottom:0}
    .rh button,.rh select {padding:7px 9px;min-width:0;max-width:100%;line-height:1.4;font-size:14px;min-height:37px}
    .rh button:focus-visible,.rh select:focus-visible {outline:3px solid #1772b0;outline-offset:2px}
    .rh .rh-go {color:#fff;background:#006552;border-color:#006552;font-weight:650}
    .rh .rh-go:enabled:hover {background:#004d43}
    .rh label {display:block;color:#49617a;font-size:13px;font-weight:600;margin:5px 0 8px}
    .rh label select {display:block;width:100%;margin-top:2px}
    .rh .rh-picker {flex:1;min-width:110px;margin:0}
    .rh .rh-note {font-size:13px;color:#47617b}
    .rh .rh-msg {min-height:2.9em;font-size:13px;margin:7px 0;color:#185745}
    .rh .rh-band {display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;margin-top:4px}
    .rh .rh-cell {border:1px solid #d1dfeb;background:#eef3f7;text-align:center;padding:4px 1px;border-radius:4px;font-weight:700;line-height:1.5;font-variant-numeric:tabular-nums}
    .rh .rh-cell small {display:block;font-weight:500;font-size:11px}
    .rh .rh-fresh {background:#d7f7e8;color:#005444;border-color:#82d0b6}
    .rh .rh-absent {background:white;border-style:dashed;color:#526b80}
    .rh .rh-label {font-weight:600;margin-top:8px}
    .rh .rh-metrics {display:grid;grid-template-columns:repeat(3,1fr);gap:6px}
    .rh .rh-metrics div {padding:9px;background:#eef5f9;border-radius:6px;font-size:13px}
    .rh .rh-metrics strong {display:block;font-size:17px}
    .rh .rh-result {padding:9px;background:#edf9f5;border-left:3px solid #007762;margin:9px 0}
    .rh details {margin-top:8px}
    .rh summary {font-weight:600;color:#075c52;cursor:pointer}
    .rh .rh-ops {border-bottom:1px solid #dbe6ed;padding:6px 0;font-size:13px}
    @container (max-width:630px){.rh .rh-row {grid-template-columns:1fr}.rh .rh-metrics {grid-template-columns:1fr}.rh .rh-box{padding:10px}.rh .rh-band{gap:2px}.rh .rh-cell small{font-size:10px}.rh .rh-metrics strong{display:inline;margin-left:6px}}
    </style>
    <div class="rh">
      <div class="rh-head"><span class="rh-tag">MS1 &nbsp; / &nbsp; LOCAL REHEARSAL</span><button type="button" data-rh="reset">Reset exercise</button></div>
      <h1>Change one Skill at Round 6</h1>
      <p>First launch the unchanged fork. Then save the fast strategy, pin it at site A and launch again. Compare the new work with the original seven Rounds.</p>
      <div class="rh-row">
        <section class="rh-box">
          <h2>1 &nbsp; Edit a catalog definition</h2>
          <label>Component<select data-rh="kind"></select></label>
          <label><span data-rh="field"></span><select data-rh="edit"></select></label>
          <div class="rh-bar"><button type="button" data-rh="save">Save revision</button><button type="button" data-rh="check">Check draft</button></div>
          <div class="rh-msg" role="status" data-rh="catalog"></div>
          <span class="rh-note">Only Skill revisions can be pinned here. Other components have independent draft checks. Saving never repins a caller.</span>
        </section>
        <section class="rh-box">
          <h2>2 &nbsp; Preview the historical fork</h2>
          <label>Committed boundary<select data-rh="cut"><option>Before R6 · original goal 70 µs</option><option>After R6 · change goal to 68 µs</option><option>After R7 · terminal</option><option>Before R6 · inject 68 µs at local R5</option></select></label>
          <label>Site A · branch Skill<select data-rh="pin"></select></label>
          <p class="rh-note">Site B stays on v1. Both sites run in every new Round. The parent keeps both v1 bindings.</p>
          <div class="rh-msg" role="status" data-rh="preview"></div>
          <button type="button" class="rh-go" data-rh="launch">Launch local fork</button>
        </section>
      </div>
      <section class="rh-box">
        <div class="rh-bar"><h2>3 &nbsp; Compare runs · µs</h2><label class="rh-picker">Saved branch<select data-rh="view" disabled><option>None yet</option></select></label></div>
        <div class="rh-label">Parent P &nbsp;·&nbsp; 130 µs at entry &nbsp;·&nbsp; target reached in R7</div>
        <div class="rh-band" data-rh="parent"></div>
        <div class="rh-note">R6 passes the 3% gain gate. Its required ≤70 µs assertion still fails even though execution completes at R7.</div>
        <div data-rh="report" hidden>
          <div class="rh-label" data-rh="label"></div>
          <div class="rh-band" data-rh="child"></div>
          <div class="rh-result" role="status" data-rh="result"></div>
          <div class="rh-metrics" data-rh="metrics"></div>
          <p class="rh-note" data-rh="usage"></p>
          <details><summary>Inspect fresh operations and token reports</summary><div data-rh="ledger"></div></details>
        </div>
      </section>
      <p class="rh-note">Synthetic fixture · no acceptance credit. This exercise summarizes each outer Round with two site calls and local validation. The installed product must also trace inner Rounds and retries. No model, GPU, repository or network calls. This topic uses local memory and resets when you switch topics. References: R09, R25, DBG-02–04, USG-06–07.</p>
    </div>`;
  const el = k => root.querySelector('[data-rh="' + k + '"]');
  const options = (select, texts, index) => {
    select.replaceChildren(...texts.map(text => new Option(text)));
    select.selectedIndex = index;
  };
  // Draft values come from fixed local examples. No evaluation of user text.
  const defs = [
    ['Skill · strategy', 'Choice at 80 µs', ['Slow plan', 'Fast plan'], ['Plan slow','Plan fast']],
    ['Model · local profile', 'Response format', ['Text', 'Typed result'], ['Text received', 'Typed result validated']],
    ['Tool · fixture reader', 'Requested operation', ['Read', 'Write'], ['Read allowed', 'Denied by read-only grant']],
    ['Data · latency', 'Unit on a µs port', ['µs','ms'], ['Units match','Blocked until explicitly converted']],
    ['Agent · analyst', 'Skill binding', ['Pinned v1', 'Floating latest'], ['Pinned input resolved', 'Mutable binding rejected']],
    ['Workflow · optimize', 'Child reference', ['Leaf', 'Self'], ['Acyclic path', 'Recursive reference rejected']],
    ['Policy · local effects', 'Requested scope', ['Simulated only', 'Production writes'], ['Within host policy', 'Wider grant denied']]
  ].map(([name,field,values,diagnostics], i) => ({name,field,values,diagnostics,versions:[0],draft:0,allowSecond:i<2}));
  const parent = Object.freeze([120,110,100,90,80,76,69]);
  const branches = [];
  const kind = el('kind'), edit = el('edit'), pin = el('pin'), cut = el('cut'), view = el('view');
  const sel = () => defs[kind.selectedIndex];
  const plans = defs[0];
  const planName = version => 'v' + (version + 1) + ' · ' + plans.values[plans.versions[version]];
  function pins(index) { options(pin, plans.versions.map((_,i) => planName(i)), index); }
  function updateEdit() {
    const d = sel();
    el('save').disabled = d.versions.at(-1) === d.draft || (d.draft === 1 && !d.allowSecond);
    el('catalog').textContent = 'Latest v'+d.versions.length+' · '+d.values[d.versions.at(-1)]+'. Draft check · '+d.diagnostics[d.draft]+'.';
  }
  function changeKind(){
    const d=sel();
    el('field').textContent=d.field;
    options(edit,d.values,d.draft);
    updateEdit();
  }
  function preview() {
    const terminal = cut.selectedIndex===2;
    el('launch').disabled=terminal;
    pin.disabled=cut.selectedIndex!==0;
    if (pin.disabled) pin.selectedIndex=0;
    el('preview').textContent = terminal ? 'No continuation after R7. Choose an earlier boundary to launch.' :
      cut.selectedIndex===3 ? 'Carry 80 µs. Replace the final R6 local sample for this branch only. Keep both Skill pins.' :
      cut.selectedIndex===1 ? 'Carry 76 µs. Inherit R1–6. Run R7 only. The goal changes after the cutoff.' :
      'Carry 80 µs. Inherit R1–5. Up to two new Rounds. A uses '+planName(pin.selectedIndex)+'.';
  }
  function save(){
    if(el('save').disabled) return;
    const d=sel();
    d.versions.push(d.draft);
    if(d===plans) pins(pin.selectedIndex);
    updateEdit();
    el('catalog').textContent='Saved v'+d.versions.length+' · '+d.values[d.draft]+'. '+(d===plans?'Select the new revision at site A to try it.':'The active workflow keeps its pins.');
  }
  function drawBand(target, values, inherited) {
    target.replaceChildren(...parent.map((_,i)=>{
      const absent=i>=values.length, fresh=i>=inherited;
      const cell=document.createElement('div');
      cell.className='rh-cell'+(absent?' rh-absent':fresh?' rh-fresh':'');
      const r=document.createElement('small'), origin=document.createElement('small');
      r.textContent='R'+(i+1);
      origin.textContent=absent?'absent':fresh?'new':target===el('parent')?'P':'from P';
      cell.append(r,absent?'—':String(values[i]),origin);
      return cell;
    }));
  }
  // Fresh entries are evaluated from the selected Skill and synthetic observations.
  function launch(){
    if(cut.selectedIndex===2) return;
    const inherited=cut.selectedIndex===1?6:5, goal=inherited===6?68:70;
    const version=pin.selectedIndex, selected=plans.versions[version];
    const id='F'+(branches.length+1), injected=cut.selectedIndex===3;
    const values=parent.slice(0,inherited), rounds=[];
    for(let n=inherited+1;n<=7;n++){
      const baseline=values.at(-1);
      const plan=baseline===80?(selected===1?'fast':'slow'):'finish';
      const sample=injected && n===6 ? 68 : {fast:68,slow:76,finish:69}[plan];
      const gain=100*(baseline-sample)/baseline;
      const accepted=100*(baseline-sample)>=3*baseline;
      const carry=accepted?sample:baseline;
      const calls=[{site:'A',pin:version+1,tokens:0},{site:'B',pin:1,tokens:null}];
      rounds.push({ref:id+'.R'+n,plan,gain,baseline,carry,accepted,calls});
      values.push(carry);
      if(accepted && carry<=goal)break;
    }
    branches.push({id,version,inherited,goal,values,rounds,injected});
    if(branches.length===1)view.replaceChildren();
    view.add(new Option(id+' · '+(injected?'injected sample':planName(version))+' · from R'+(inherited+1)));
    view.disabled=false;
    view.selectedIndex=branches.length-1;
    report();
  }
  function report(){
    const trial=branches[view.selectedIndex];
    if(!trial) return;
    const {id,version,inherited,goal,values,rounds}=trial;
    const calls=rounds.flatMap(r=>r.calls), known=calls.filter(c=>c.tokens!==null);
    const subtotal=known.reduce((sum,c)=>sum+c.tokens,0);
    const total=known.length===calls.length?subtotal:'unknown';
    const status=values.at(-1)<=goal?'Target reached':'Partial · budget_exhausted';
    const quality=values[5]<=70?'pass':'fail'+(inherited===6?' (inherited)':'');
    el('report').hidden=false;
    el('label').textContent=id+' · A '+planName(version)+' · B v1 · goal ≤'+goal+' µs'+(trial.injected?' · local R5 sample override':'');
    drawBand(el('child'),values,inherited);
    el('result').textContent=status+' at R'+values.length+' · '+values.at(-1)+' µs. R6 assertion · '+quality+'. Parent P remains at 69 µs.';
    const stats=[['Inherited Rounds', inherited+' · 0 new calls'],['New Rounds',rounds.length+' · '+calls.length+' site calls'],['Fresh site tokens',total]];
    el('metrics').replaceChildren(...stats.map(([label,value])=>{
      const div=document.createElement('div'), strong=document.createElement('strong');
      strong.textContent=value;
      div.append(label,strong);return div;
    }));
    el('usage').textContent='Reported subtotal · '+subtotal+' tokens across '+known.length+' of '+calls.length+' new site calls. A reports zero. B supplies no count. Earlier usage belongs to P. Validation is local.';
    el('ledger').replaceChildren(...rounds.map(r=>{
      const row=document.createElement('div');row.className='rh-ops';
      const text = r.calls.map(c=>r.ref+'.'+c.site+' · v'+c.pin+' · '+(c.tokens===null?'unknown':c.tokens)+' tokens').join('   /   ');
      row.append(text,document.createElement('br'),r.ref+'.Check · '+r.plan+(trial.injected?' with override':'')+' · '+r.baseline+' → '+r.carry+' µs · gain '+Number(r.gain.toFixed(2))+'% · '+(r.accepted?'accepted':'rejected'));
      return row;
    }));
  }
  options(kind,defs.map(d=>d.name),0);
  pins(0);changeKind();preview();drawBand(el('parent'),parent,7);
  kind.onchange=changeKind;
  edit.onchange=()=>{sel().draft=edit.selectedIndex;updateEdit();};
  el('check').onclick=()=>{updateEdit();el('catalog').textContent='Isolated check · '+sel().diagnostics[sel().draft]+'. No run created.';};
  el('save').onclick=save;
  cut.onchange=pin.onchange=preview;
  el('launch').onclick=launch;
  view.onchange=report;
  el('reset').onclick=()=>mountRehearsal(root);
}

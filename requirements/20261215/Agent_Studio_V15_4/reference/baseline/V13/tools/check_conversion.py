"""Reference metadata and authoring checks only. No product code is invoked."""
if __package__:
    from .fixture_checks import case_index, strict_json
else:
    from fixture_checks import case_index, strict_json
from pathlib import Path
import csv, json, sys, hashlib
from copy import deepcopy
root=Path(__file__).resolve().parents[1]
def unique(pairs):
    d=dict(pairs)
    require(len(d)==len(pairs),'duplicate JSON key')
    return d
def obj(name):
    return strict_json((root/'fixtures'/name).read_text(encoding='utf8'))
def require(ok,why):
    if not ok: raise ValueError(why)
def reject(fn):
    try: fn()
    except ValueError:return
    raise ValueError('invalid fixture accepted')
def identical(a,b):
    # Python equality alone treats True, 1 and 1.0 as equal even inside dicts.
    return json.dumps(a,sort_keys=True,allow_nan=False)==json.dumps(b,sort_keys=True,allow_nan=False)
def validate_legacy(src,manifest,expected,original):
    require(set(manifest)=={'id','revision','schemaVersion','sourceSha256','registry','bindings'},'legacy manifest shape')
    for record in (src,manifest,expected):
        require(type(record['schemaVersion']) is int and type(record['revision']) is int and record['revision']>0,
                'legacy version fields')
    require(manifest['sourceSha256']==hashlib.sha256(original).hexdigest(),'legacy bytes')
    require(identical(strict_json(original),src),'legacy document')
    require(src['schemaVersion']==manifest['schemaVersion']==1 and 'registry' not in src,'legacy version')
    require(all(manifest[k]==src[k] for k in ('id','revision')),'manifest identity')
    export=deepcopy(src)
    export.update(schemaVersion=2,registry=manifest['registry'])
    seen=set()
    for r in manifest['bindings']:
        require(set(r)=={'path','handler','role','skill'},'legacy binding shape')
        path=tuple(r['path'])
        require(len(path)==2 and path[0]=='review_loop' and path not in seen,'manifest path')
        seen.add(path)
        node=export['nodes'][path[0]]['nodes'].get(path[1],{})
        require(node.get('kind')=='agent' and node['handler']==r['handler'],'manifest binding')
        for k in ('role','skill'):
            require(node.get(k,r[k])==r[k],'conflicting binding')
            node[k]=r[k]
    require(identical(export,expected),'legacy projection')
def validate(old,parent,w,b):
    graph_keys={'schemaVersion','id','revision','entry','data','nodes','registry','returns'}
    for graph in (old,parent,w):
        require(set(graph)==graph_keys and type(graph['schemaVersion']) is int
                and type(graph['revision']) is int and graph['revision']>0,'graph contract')
    require(set(b)==set('scope source candidate singleAgent workflowAgent publicOutcomeByReturn originalStep registry'.split()),
            'fixture binding shape')
    require(set(b['registry'])=={'release','inheritsExactSignatures','add'} and
            set(b['workflowAgent'])=={'id','revision','workflow'},'binding fields')
    for pin in (b['source'],b['candidate'],b['singleAgent'],b['workflowAgent'],
                b['workflowAgent']['workflow'],parent['nodes']['analyze']['workflow']):
        require(type(pin['revision']) is int and pin['revision']>0,'invalid pinned revision')
    require(old['id']=='candidate' and old['revision']==1 and w['id']=='analyze-wrapper' and w['revision']==1,'fixture versions')
    require(w['entry']=='work' and set(w['nodes'])=={'work','seal'},'child shape')
    require(old['returns']==parent['returns']==['completed'],'parent returns')
    require(b['source']==dict(id='candidate',revision=1,site=['analyze']) and b['candidate']==dict(id='candidate',revision=2,site=['analyze']),'binding sites')
    require(b['originalStep']==['analyze','work'] and b['scope']=='fixture','origin')
    require(b['workflowAgent']['id']=='analysis-composite' and b['workflowAgent']['revision']==1,'composite identity')
    require(b['registry']['release']=='composition-conversion@1' and old['registry']=='composition-fixture@1','registry names')
    seal={'kind':'end','input':{'plan':'PlanRef'},'output':{'plan':'PlanRef'},'operation':'identity','returns':['completed'],'effects':[]}
    require(b['registry']['add']=={'fixture.sealPlan':seal},'registry addition')
    a=old['nodes']['analyze']
    call=parent['nodes']['analyze']
    work=w['nodes'][w['entry']]
    end=w['nodes']['seal']
    require(b['singleAgent']==dict(id='analysis',revision=7,leaf={k:a[k] for k in ('handler','skill','role')}),'source identity')
    # This oracle targets candidate@1. Check the original contract first.
    # Comparing three equally damaged copies would otherwise give a false pass.
    require(old['entry']=='analyze' and set(old['nodes'])=={'analyze','implement','return'},'source entry')
    require(set(a)=={'kind','handler','skill','role','in','out','next'} and
            (a['handler'],a['role'],a['skill'])==('demo.analyze','demo.analyst','demo.analyst@1'),'source configuration')
    require(a['in']==dict(base='base',outerRound='outer',attempt='attemptNo') and
            a['out']==dict(plan='plan') and a['next']=={'done':{'node':'implement'}},'source mapping')
    for port,key in a['in'].items():
        require(old['data'][key]=={'input':'baseUs' if port=='base' else port,'type':'LatencyUs' if port=='base' else 'Iteration'},'source input type')
    require(old['data']['plan']=={'type':'PlanRef'},'source output type')
    require(a['kind']==work['kind']=='agent','original step must remain a Single Agent')
    require(set(work)==set(a) and set(end)=={'kind','handler','in','out'},'closed child')
    require(set(work['out'])==set(end['out'])==set(a['out']),'child port set')
    ids=list(work['in'].values())+list(work['out'].values())+list(end['out'].values())
    require(len(ids)==len(set(ids)) and set(ids)==set(w['data']),'child data set')
    require(parent['schemaVersion']==w['schemaVersion']==old['schemaVersion']==4,'schema')
    require(parent['revision']==old['revision']+1 and old['id']==parent['id'],'caller')
    require(identical(parent['data'],old['data']) and parent['entry']==old['entry'],'caller data')
    require(identical({k:v for k,v in parent['nodes'].items() if k!='analyze'},{k:v for k,v in old['nodes'].items() if k!='analyze'}),'unrelated edit')
    require(set(call)=={'kind','workflow','in','out','next'} and call['kind']=='workflowAgent','closed call')
    require(call['workflow']==b['workflowAgent']['workflow']==dict(id=w['id'],revision=w['revision']),'wrong pin')
    require(w['registry']==parent['registry']==b['registry']['release'] and b['registry']['inheritsExactSignatures']==old['registry'],'registry')
    require(all(identical(work[k],a[k]) for k in a if k not in ('in','out','next')),'lost configuration')
    require(call['in']==a['in'] and call['out']==a['out'],'changed port IDs')
    require(set(work['in'])==set(a['in']),'input keys')
    for port,key in a['in'].items():
        require(w['data'][work['in'][port]]=={'input':port,'type':old['data'][key]['type']},'input map')
    require(work['next']=={'done':{'node':'seal'}} and work['out']==end['in'],'not sealed')
    require(w['returns']==['completed'] and end['kind']=='end' and end['handler']=='fixture.sealPlan','end')
    for port,key in a['out'].items():
        internal,public=work['out'][port],end['out'][port]
        require(internal!=public and w['data'][internal]==w['data'][public]==old['data'][key],'output shape')
    require(b['publicOutcomeByReturn']=={'completed':'done'} and call['next']=={'completed':a['next']['done']},'route')
def check_path(start,adj,aliases=None,anc=(),limit=8):
    aliases=aliases or {}
    alias_chain=[]
    while start in aliases:
        require(start not in alias_chain,'alias cycle')
        alias_chain.append(start)
        start=aliases[start]
    require(start in adj,'missing pin')
    ident=start.split('@')[0]
    require(ident not in anc,'cycle '+str(anc+(ident,)))
    require(len(anc)<limit,'depth')
    for child in adj[start]:check_path(child,adj,aliases,anc+(ident,),limit)
def rows(p):
    with p.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f,strict=True)
        require(reader.fieldnames and len(reader.fieldnames)==len(set(reader.fieldnames)),'CSV header')
        data=list(reader)
        require(all(None not in row and None not in row.values() for row in data),'CSV shape')
        return data
def evidence(path,filled,suite='Conversion',size=16):
    tests={r['case_id']:r for r in case_index(root).values() if r['suite']==suite}
    data=rows(path)
    require(len(tests)==len(data)==size and {r['ID'] for r in data}==set(tests),'case membership')
    for r in data:
        require(set(r)==set('ID Module Scenario Status Owner Build Environment Fixture Command RunOrSession Observed Evidence FirstDisagreement'.split()),
                'wrong evidence columns')
        case=tests[r['ID']]
        require((r['Module'],r['Scenario'])==(case['module'],case['scenario']),'scenario')
        if filled:
            require(r['Status']=='pass' and all(r[k].strip() for k in 'Owner Build Environment Fixture Command RunOrSession Observed Evidence'.split()),'missing evidence '+r['ID'])
        else:require(r['Status']=='unverified','false result')
    require(len({r['Build'] for r in data})==1,'mixed builds')
    return data[0]['Build']
if __name__=='__main__':
    a=obj('graphs/candidate.json')
    p,c,b=[obj('conversion/'+f+'.json') for f in ('parent','child','binding')]
    validate(a,p,c,b)
    src=obj('conversion/legacy-source.json')
    manifest=obj('conversion/legacy-manifest.json')
    expected=obj('graphs/wiki-evidence-review.json')
    raw=(root/'fixtures/conversion/legacy-source.json').read_bytes()
    validate_legacy(src,manifest,expected,raw)
    bindings=manifest['bindings']
    for bad in (bindings[:-1],bindings+bindings[:1],[dict(bindings[0],role='other')]+bindings[1:]):
        reject(lambda:validate_legacy(src,dict(manifest,bindings=bad),expected,raw))
    reject(lambda:validate_legacy(src,manifest,expected,raw+b' '))
    wrong=deepcopy(b)
    wrong['registry']['add']['fixture.sealPlan']['effects']=['write']
    reject(lambda:validate(a,p,c,wrong))
    wrong=deepcopy(b)
    wrong['singleAgent']['leaf']['skill']='wrong'
    reject(lambda:validate(a,p,c,wrong))
    reject(lambda:validate(a,dict(p,returns=['partial']),c,b))
    reject(lambda:validate(a,p,dict(c,revision=True),b))
    reject(lambda:validate(a,p,dict(c,data=dict(c['data'],unbound={})),b))
    reject(lambda:json.loads('{"id":1,"id":2}',object_pairs_hook=unique))
    for which in ('role','handler','skill'):
        wrong=deepcopy(c)
        wrong['nodes']['work'][which]='changed'
        reject(lambda:validate(a,p,wrong,b))
    for k,v in [('next',{'partial':{'node':'implement'}}),('skill','copied'),('out',{})]:
        wrong=deepcopy(p)
        wrong['nodes']['analyze'][k]=v
        reject(lambda:validate(a,wrong,c,b))
    check_path('A',{'A':['B','B'],'B':['C'],'C':[]})
    reject(lambda:check_path('A',{'A':['A']}))
    reject(lambda:check_path('A@2',{'A@2':['B'],'B':['X'],'A@1':[]},{'X':'A@1'}))
    reject(lambda:check_path('X',{},dict(X='Y',Y='X')))
    reject(lambda:check_path('missing',{}))
    chain={str(i):[str(i+1)] for i in range(1,8)}
    chain.update({'8':[],'1':['8','2']})
    check_path('1',chain)
    chain.update({'8':['9'],'9':[]})
    reject(lambda:check_path('1',chain))
    evidence(root/'acceptance/Conversion_Evidence.csv',False)
    evidence(root/'acceptance/V11_Evidence.csv',False,'V11 Integration',25)
    if len(sys.argv)>3:raise SystemExit('usage: check_conversion.py [conversion.csv [integration.csv]]')
    if len(sys.argv)>1:
        build=evidence(Path(sys.argv[1]),True)
        if len(sys.argv)>2:require(build==evidence(Path(sys.argv[2]),True,'V11 Integration',25),'mixed M6 builds')
    print('Schema 1 projection and negative mutations OK. Checked 25 integration template records.')
    print('Conversion fixture OK. Closed schema 4 call, source fields, named ports, outcome, alias, sibling and depth checks. 16 evidence rows.')


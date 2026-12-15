"""Verify a pilot CSV, or create a new unfilled copy with --template PATH."""
if __package__:
    from .fixture_checks import case_index
else:
    from fixture_checks import case_index
import csv,re,sys
from pathlib import Path
if __package__:
    from .card_probe import load
else:
    from card_probe import load
p=Path(__file__).resolve().parents[1]
def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f,strict=True)
        require(reader.fieldnames and len(reader.fieldnames)==len(set(reader.fieldnames)),'CSV header')
        data=list(reader)
        require(all(None not in row and None not in row.values() for row in data),'CSV row shape')
        return data
def require(ok,msg):
    if not ok:raise ValueError(msg)
args=sys.argv[1:]
creating=args[:1]==['--template']
if len(args)>(2 if creating else 1) or any(v.startswith('--') for v in args[int(creating):]):
    raise SystemExit('usage: check_pilot.py [results.csv | --template [new.csv]]')
cards=rows(p/'Workcards.csv')
require(len(cards)==22 and {x['ID'] for x in cards}=={f'W{i:02d}' for i in range(1,23)},'card inventory')
for x in cards:
    require(set(x)=={'ID','Area','Owner role','Outcome','Interface','Independent acceptance'} and
            all(v.strip() for v in x.values()),'incomplete card '+x['ID'])
    obj=load(x['ID'])
    require(obj['operation']==x['Interface'] and obj['card']==x['ID'] and len(obj['examples'])==2 and 'error' in obj['examples'][1]['response'],x['ID'])
cases=case_index(p)
mandatory=(p/'acceptance/M1.txt').read_text(encoding='utf-8').split()
require(len(mandatory)==len(set(mandatory))==42 and set(mandatory)<=cases.keys(),'manifest')
# Architecture marks its pilot cases in the source. The other 22 IDs are
# explicit in Pilot-42 and must not drift with a regenerated evidence file.
pilot={k for k,v in cases.items() if v['suite']=='Architecture' and v['scenario'].startswith('M1.')}
pilot.update('LIB-01 LIB-02 LIB-04 CFG-02 DBG-01 DBG-02 DBG-03 DBG-04 DBG-14 DBG-15 DBG-18 DBG-19 DBG-20 DBG-29 USG-01 USG-06 USG-07 AST-01 AST-02 REG-01 REG-02 REG-03'.split())
require(set(mandatory)==pilot,'incorrect Pilot-42 membership')
gates=['G'+str(i) for i in range(1,7)]
ids=mandatory+gates
expected={k:cases[k]['scenario'] for k in mandatory}
delivery=(p/'Parallel_Delivery.md').read_text(encoding='utf-8').splitlines()
gate_lines=[(m[1],line) for line in delivery if (m:=re.match(r'^\s*\|\s*(G[0-9]+)\s*/',line))]
require(len(gate_lines)==len(gates) and {k for k,_ in gate_lines}==set(gates),'ambiguous gate roster')
expected.update(gate_lines)
def check_cases(results):
    require(len(results)==len(ids) and {x['ID'] for x in results}==set(ids),'missing or duplicate result')
    for row in results:
        require(set(row)==set('ID Scenario Owner Build Status Evidence StoreA StoreB'.split()),'wrong pilot columns')
        require(row['Scenario']==expected[row['ID']],'wrong scenario '+row['ID'])
if not creating:
    template=rows(p/'acceptance/M1_Evidence.csv')
    check_cases(template)
    require(all(row['Status']=='unverified' for row in template),'template result')
print('Structure OK: 22 cards, 42 mandatory cases and 6 gates.')
if creating:
    target=Path(args[1]) if len(args)==2 else p/'acceptance/M1_Evidence.csv'
    if target.exists(): raise SystemExit('Refusing to overwrite evidence. Use --template with a new path.')
    with target.open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow('ID Scenario Owner Build Status Evidence StoreA StoreB'.split())
        for k in ids:w.writerow([k,expected[k],'','','unverified','','',''])
elif args:
    results=rows(Path(args[0]))
    check_cases(results)
    require(len({x['Build'] for x in results})==1,'mixed builds')
    for x in results:
        require(x['Status']=='pass' and all(x[k].strip() for k in ('Owner','Build','Evidence')),x['ID']+' lacks passing evidence')
        if x['ID']=='G6':require(x['StoreA'].strip() and x['StoreB'].strip() and x['StoreA'].strip().casefold()!=x['StoreB'].strip().casefold(),'G6 independent stores')
    print('Evidence fields complete. Human review of actual linked evidence is still required.')

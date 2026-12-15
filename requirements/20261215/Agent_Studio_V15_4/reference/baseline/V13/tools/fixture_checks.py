"""Shared structural checks. Never infer a passing execution from inventory metadata."""
import csv
import json
import re

SOURCES={
    'Conversion':'acceptance/Conversion.md', 'Architecture':'acceptance/Architecture.md',
    'Product':'acceptance/Product.md', 'Inspection':'acceptance/Inspection.md',
    'Debugger':'acceptance/Debugger.md', 'Evaluation':'acceptance/Evaluation.md',
    'Engine':'acceptance/Engine.md', 'Skill Editor':'acceptance/Skills.md',
    'V11 Integration':'acceptance/Integration.md', 'Native canvas':'contracts/Native.md',
    'Composition':'contracts/Composition.md'
}

# Case ownership is a release contract. The two evidence CSV files cannot
# corroborate one another if the same incorrect module was copied into both.
MODULES={
    'Conversion':'05-Agents','Architecture':'11-Architecture','Skill Editor':'03-Skills',
    'Inspection':'08-Inspection','Debugger':'09-Debugger','Evaluation':'10-Evaluation',
    'Native canvas':'06-Canvas','Composition':'05-Agents'
}
OWNERS={
    'Product':{'LIB':'01-Library','ADP':'02-Adapters','DAT':'04-Data','AGT':'05-Agents',
               'VIS':'06-Canvas','RUN':'07-Runtime','OBS':'08-Inspection'},
    'Engine':{'CFG':'06-Canvas',**dict.fromkeys(('ENG','ISO','WIKI','PERF','REC'),'07-Runtime')},
    'V11 Integration':{'UIX':'06-Canvas','NLP':'07-Runtime','TXN':'07-Runtime',
                       'BRK':'09-Debugger','INT':'11-Architecture'}
}

def strict_json(raw):
    def unique(pairs):
        obj=dict(pairs)
        if len(pairs)!=len(obj):
            raise ValueError('duplicate JSON key')
        return obj
    def invalid(number):
        raise ValueError('invalid JSON number '+number)
    if isinstance(raw,(bytes,bytearray)):
        raw=raw.decode('utf-8')
    value=json.loads(raw,object_pairs_hook=unique,parse_constant=invalid)
    # A syntactically legal exponent can overflow the local float representation.
    json.dumps(value,allow_nan=False,ensure_ascii=False).encode("utf-8")
    return value

def case_index(root):
    sources={k:(root/p).read_text(encoding='utf-8-sig').splitlines() for k,p in SOURCES.items()}
    index={}
    with (root/'acceptance/Cases.csv').open(encoding='utf-8-sig',newline='') as handle:
        reader=csv.DictReader(handle,strict=True)
        if reader.fieldnames!='case_id suite module source line scenario'.split():
            raise ValueError('invalid case inventory header')
        for row in reader:
            if None in row or not all(value and value.strip() for value in row.values()):
                raise ValueError('invalid case inventory row')
            key,suite=row['case_id'],row['suite']
            if key in index or SOURCES.get(suite)!=row['source']:
                raise ValueError('duplicate case or incorrect source '+key)
            owner=MODULES.get(suite) or OWNERS[suite].get(key.partition('-')[0])
            if owner!=row['module']:
                raise ValueError('incorrect owning module for '+key)
            line=row['line']
            if not re.fullmatch('[1-9][0-9]*',line) or int(line)>len(sources[suite]):
                raise ValueError('incorrect case location '+key)
            source=sources[suite][int(line)-1]
            if key=='CFG-02':
                valid=source.startswith('**CFG-02 · '+row['scenario']+'**')
            else:
                valid=[v.strip() for v in source.strip('|').split('|')[:2]]==[key,row['scenario']]
            if not valid:
                raise ValueError('source disagrees with inventory for '+key)
            index[key]=row
    if len(index)!=266:
        raise ValueError('expected 266 distinct cases')
    # Verify the reverse direction as well. A duplicate or newly appended
    # source case must not disappear because the old CSV still points to a row.
    for suite,lines in sources.items():
        declared=[]
        for n,line in enumerate(lines,1):
            match=re.match(r'^\s*\|\s*([A-Z]+-[0-9]+|E[0-9]+)\s*\|',line)
            if match:
                declared.append((match[1],n))
            elif line.startswith('**CFG-02 · '):
                declared.append(('CFG-02',n))
        recorded=[(key,int(row['line'])) for key,row in index.items() if row['suite']==suite]
        if sorted(declared)!=sorted(recorded):
            raise ValueError('case inventory differs from source for '+suite)
    return index

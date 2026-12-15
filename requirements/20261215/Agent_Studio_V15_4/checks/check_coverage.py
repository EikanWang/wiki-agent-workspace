"""Verify the V15.4 trace and blank evidence forms, never a product verdict."""
import csv
import json
import re
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = 'reference/baseline/'
V13 = BASE + 'V13/'
V14 = 'reference/docs/Unified_Product.md'
LANG = 'docs/Natural_Language.md'
MS = ['MS1', 'MS2', 'MS3']
RESEARCH = {f'V13/LAB-{i:02}' for i in range(1, 4)}
CONDITIONAL = {'V13/DBG-24', 'V13/DIF-03', 'V13/CST-01', 'V13/CST-02'}
PROJECTION = 'id feature firstDue task group rule expected'.split()
RESULTS = 'actual buildSha256 catalogSha256 evidenceRef artifactSha256 reviewer observedAtUtc exclusionRef'.split()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return (ROOT / path).read_text(encoding='utf-8-sig')


def csv_rows(path):
    with (ROOT / path).open(encoding='utf-8-sig', newline='') as stream:
        records = csv.DictReader(stream)
        columns = records.fieldnames or []
        require(columns and len(columns) == len(set(columns)), f'{path} column names')
        result = list(records)
        require(all(None not in r and None not in r.values() for r in result), f'{path} row width')
        return result


def unique(values, label):
    seq = list(values)
    require(len(seq) == len(set(seq)), f'{label} duplicate')
    return set(seq)


def same(actual, expected, label):
    a = unique(actual, label)
    b = set(expected)
    require(a == b, f'{label} missing {sorted(b-a)[:5]}, unexpected {sorted(a-b)[:5]}')


def index(records, label, fields='id'):
    result = {}
    for row in records:
        key = row['id']
        require(key not in result, f'{label} duplicate {key}')
        for name in fields.split():
            require(row.get(name, '').strip(), f'{label} {key} missing {name}')
        result[key] = row
    return result


@lru_cache(maxsize=None)
def lines(path):
    return read(path).splitlines()


def check_ref(ref, context):
    path, sep, part = ref.partition('#')
    target = (ROOT / path).resolve()
    require(target.is_relative_to(ROOT) and target.is_file(), f'{context} missing local source {path}')
    if sep:
        require(re.fullmatch(r'L[1-9]\d*', part) and int(part[1:]) <= len(lines(path)),
                f'{context} invalid line {ref}')


def legacy():
    """Check the matrix against its independent case index and exact source positions."""
    old = index(csv_rows(V13 + 'acceptance/Execution_Matrix.csv'), 'Inherited checks')
    ids = [r['case_id'] for r in csv_rows(V13 + 'acceptance/Cases.csv')]
    require(len(unique(ids, 'V13 IDs')) == 266, 'V13 inventory')
    same(old, ids + [f'G{i}' for i in range(1, 7)], 'Execution matrix')
    result = {}
    for name, row in old.items():
        path = V13 + row['source']
        source = path + '#L' + row['line']
        check_ref(source, name)
        require(name in lines(path)[int(row['line'])-1], f'{name} source row')
        result[('PILOT/' if name not in ids else 'V13/') + name] = row
    return result


def scenarios():
    """Confirm the actual sections before resolving the V14 row numbers."""
    content = lines(V14)
    heads = ['### A. Build, change, convert and reuse',
             '### B. Introduce repetition and observe a failure',
             '### C. Exercise composition beyond the example']
    a, b, c = (content.index(h) for h in heads)
    numbered = [i for i in range(a+1, b) if re.match(r'^\d+\.', content[i])]
    paragraphs = [i for i in range(b+1, c) if content[i] and not content[i].startswith('|')]
    labels = ['Nested calls', 'Approval and parallel paths', 'Isolation', 'Recovery', 'Portability']
    rows = [i for i in range(c+1, content.index('', c+3)) if i > c+3]
    require(a < b < c and len(numbered) == 4 and len(paragraphs) == 3 and len(rows) == 5,
            'V14 §6 scenario count')
    for n, i in enumerate(numbered, 1):
        require(content[i].startswith(f'{n}. '), f'V14/A{n} source')
    for n, (i, start) in enumerate(zip(paragraphs, ['Group A and B', 'Set a before breakpoint',
                                                   'For a separate successful debug case']), 1):
        require(content[i].startswith(start), f'V14/B{n} source')
    for i, label in zip(rows, labels):
        require(content[i].startswith('| '+label+' |') and content[i].count('|') == 4,
                'V14/C source ' + label)
    return {f'V14/{section}{n}': i+1 for section, positions in zip('ABC', [numbered, paragraphs, rows])
            for n, i in enumerate(positions, 1)}


def sources():
    cards = [r for r in csv_rows(BASE+'Coverage.csv') if r['Kind'] == 'Requirement']
    same([r['ID'] for r in cards],
         re.findall(r'\[(R\d\d-\d\d)\]', read(V13+'Product_Requirements.md')), 'V13 source cards')
    titles = {'V13/'+r['ID']: (r['Title'], BASE+r['File']) for r in cards}
    terms = re.findall(r'^\*\*(NL-\d\d) · ([^*]+)\*\*', read(LANG), re.M)
    same([n for n, _ in terms], [f'NL-{n:02}' for n in range(1, 13)], 'Language requirements')
    titles.update({'NL/'+n: (title.strip('.'), LANG) for n, title in terms})
    require(len(titles) == 200, '188 V13 cards and 12 language requirements')
    natural = index(csv_rows('plans/NL_Acceptance.csv'), 'Language cases')
    require(len(natural) == 30, 'Language case count')
    return legacy(), {'NL/'+k:r for k, r in natural.items()}, scenarios(), titles


def load():
    p = json.loads(read('plans/Build_Order.json'))
    same([s['id'] for s in p['milestones']], MS, 'Milestones')
    data = {k: csv_rows('trace/'+k+'.csv') for k in ('Features', 'Requirements', 'Verification')}
    data['plan'] = p
    data['acceptance'] = {m: csv_rows(f'milestones/{m}/Acceptance.csv') for m in MS}
    data['evidence'] = {m: csv_rows(f'milestones/{m}/TraceEvidence.csv') for m in MS}
    return data


HUMAN = {'NATIVE/'+suffix for suffix in ('AUTHOR', 'REVIEW', 'FROZEN', 'UNSEEN', 'ASSIST', 'PORT')}
HUMAN |= {'V14/C5', 'NL/HU-01', 'NL/HU-02', 'NL/GX-01'}


def provenance(checks, features, reqs, original):
    inherited, natural, section, titles = original
    active = {f for f in features if f not in ('F-P2', 'F-LAB')}
    native = {'NATIVE/'+f[2:] for f in active}
    require(len(native) == 58 and len(features) == 60, 'Native and supplementary feature counts')
    same(checks, set(inherited) | set(natural) | set(section) | native, 'Verification inventory')
    same(reqs, set(titles) | set(section), 'Requirement inventory')
    for key, row in checks.items():
        if key in inherited:
            r = inherited[key]
            values = (r['procedure'], r['proof'], V13 + r['source'] + '#L' + r['line'], r['scope'])
        elif key in natural:
            r = natural[key]
            values = (r['action'], r['expected'], 'docs/NL_Acceptance.md', r['requirements'])
            require(row['task'] == r['task'], key+' language owner task')
        elif key in section:
            part, n = key[-2:]
            line = lines(V14)[section[key]-1]
            if part == 'A':
                action, target = f'§6A step {n}', line[3:]
            elif part == 'B':
                action, target = f'§6B test {n}', line
            else:
                name, stimulus, target = [x.strip() for x in line.strip('|').split('|')]
                action = name + ' · ' + stimulus
            values = (action, target, V14, 'V14 §6'+part)
        else:
            feature_key = 'F-'+key.split('/')[1]
            require(row['feature'] == feature_key, key+' native feature')
            f = features[feature_key]
            values = ('Demonstrate '+f['title'].lower()+' on the installed build.',
                      f['criterion'], f['contract'], 'Native feature')
        for field, expected in zip(('action', 'expected', 'source', 'scope'), values):
            require(row[field] == expected, key+' changed '+field)
        check_ref(row['source'], key)
    for key, row in reqs.items():
        linked = unique(row['features'].split(), key+' feature links')
        require(linked and linked <= set(features), key+' unknown feature')
        if key in section:
            expected = (checks[key]['action'].split(' · ')[0], V14, 'V14 §6 scenario')
            require(linked == {checks[key]['feature']}, key+' missing V14 feature link')
        elif key.startswith('NL/'):
            expected = (*titles[key], 'Language requirement')
            actual = {checks[name]['feature'] for name, case in natural.items()
                      if key[3:] in case['requirements'].split()}
            require(linked == actual, key+' incomplete language mapping')
        else:
            expected = (*titles[key], 'Source card')
        require((row['title'], row['source'], row['scope']) == expected, key+' changed requirement')
        check_ref(row['source'], key)


def assignment(features, checks, tasks, task_ms, groups):
    require({f['task'] for f in features.values()} == set(tasks) | {'-'}, 'Uncovered task')
    for key, row in features.items():
        require(re.fullmatch('F-[A-Z][A-Z0-9-]*', key), 'Malformed feature ID '+key)
        check_ref(row['contract'], key)
        t, g, m = row['task'], row['group'], row['firstDue']
        if key == 'F-LAB':
            require((m, t, g, row['owner']) == ('LAB', '-', '-', 'Research'), 'LAB assignment')
            rule = 'research'
        else:
            require(t in tasks and m == task_ms[t], key+' first due')
            require(g in groups and t in groups[g]['tasks'].split(), key+' unrelated group')
            require(row['owner'] == tasks[t]['owner'], key+' owner')
            rule = 'conditional' if key == 'F-P2' else 'human' if 'NATIVE/'+key[2:] in HUMAN else 'required'
        require(row['rule'] == rule, key+' feature rule')
        same(row['checks'].split(), [k for k, c in checks.items() if c['feature'] == key], key+' checks')
    for key, row in checks.items():
        require(row['feature'] in features, key+' unknown feature')
        feature = features[row['feature']]
        require(all(row[k] == feature[k] for k in ('task', 'group', 'firstDue', 'owner')),
                key+' verification assignment')
        rule = ('research' if key in RESEARCH else 'conditional' if key in CONDITIONAL
                else 'human' if key in HUMAN else 'required')
        require(row['rule'] == rule, key+' eligibility rule')
        require((row['firstDue'] == 'LAB') == (key in RESEARCH), key+' research classification')
        if key != 'V13/DBG-24':
            require(row['rule'] == feature['rule'], key+' feature and case rule disagree')
    required_tasks = {
        'K01': 'F-CATALOG F-MODEL F-TOOL F-POLICY',
        'K02': 'F-SKILL',
        'T01': 'F-USAGE',
        'H01': 'F-FORK F-LEDGER',
    }
    for t, ids in required_tasks.items():
        require(task_ms.get(t) == 'MS1', t+' must be part of MS1')
        for key in ids.split():
            require(key in features and features[key]['task'] == t, key+' missing MVP task '+t)
    anchors = {
        'K01': 'LIB-03 LIB-04 ADP-01 ADP-02 ADP-03',
        'K02': 'E01 E02 E03 E04 E05 E25',
        'T01': 'USG-01 USG-02 USG-03 USG-04 USG-05 USG-06 USG-09',
        'H01': 'BRK-06 DBG-01 USG-07 DAT-05',
        'C02': 'WFA-12',
    }
    for t, ids in anchors.items():
        for k in ids.split():
            require(checks['V13/'+k]['task'] == t, k+' expected at '+t)


def validate(data, original):
    features = index(data['Features'], 'Features',
                     'id title firstDue task group owner rule contract criterion checks')
    reqs = index(data['Requirements'], 'Requirements', 'id title features source scope')
    checks = index(data['Verification'], 'Checks',
                   'id feature firstDue task group rule expected action owner source scope')
    p = data['plan']
    tasks = index(p['tasks'], 'Plan tasks', 'id owner')
    stages = p['milestones']
    require([m['id'] for m in stages] == MS, 'Milestone progression')
    same([t for m in stages for t in m['tasks']], tasks, 'Milestone tasks')
    task_ms = {t:m['id'] for m in stages for t in m['tasks']}
    groups = index([g for s in MS for g in data['acceptance'][s]], 'Acceptance', 'id tasks cases')
    for i, stage in enumerate(stages):
        m = stage['id']
        require(stage['requiresAccepted'] == MS[max(0, i-1):i], m+' predecessor')
        registered = stage['acceptanceChecks']
        same([r['id'] for r in data['acceptance'][m]], registered, m+' groups')
        for g in registered:
            row = groups[g]
            require(g.startswith(m+'-') and set(row['tasks'].split()) <= set(stage['tasks']),
                    g+' task from a different milestone')
            same(row['cases'].split(), [k for k,c in checks.items() if c['group'] == g], g+' checks')
        due = {k for k, c in checks.items() if c['firstDue'] == m}
        cumulative = {k for k, c in checks.items() if c['firstDue'] in MS[:i+1]}
        same([k for g in registered for k in groups[g]['cases'].split()], due, m+' first due')
        require((stage['newTraceCount'], stage['cumulativeTraceCount']) ==
                (len(due), len(cumulative)), m+' trace counts')
        forms = index(data['evidence'][m], m+' forms')
        same(forms, cumulative, m+' cumulative forms')
        for key, row in forms.items():
            require(set(row) == set(PROJECTION + RESULTS + ['status']), m+' form columns')
            require(all(row[k] == checks[key][k] for k in PROJECTION), m+' '+key+' form projection')
            require(row['status'] == 'unverified' and not any(row[k] for k in RESULTS),
                    m+' '+key+' result already filled')
    provenance(checks, features, reqs, original)
    same(set(t for r in reqs.values() for t in r['features'].split()), set(features), 'Requirements cover every capability')
    assignment(features, checks, tasks, task_ms, groups)
    # These cards either cite named cases or identify the capability directly.
    # Foreign keys alone cannot detect a plausible but incorrect feature assignment.
    related = {
        'R12-01':'V13/CFG-02', 'R17-07':'V13/CMP-03 V13/TRC-06',
        'R20-02':'V13/OBS-02', 'R20-03':'V13/AGT-04',
        'R20-05':'V13/WIKI-02 V13/PERF-01', 'R30-04':'V13/REG-04',
        'R32-01':'PILOT/G1', 'R32-02':'V13/DBG-03',
    }
    for card, ids in related.items():
        for k in ids.split():
            require(checks[k]['feature'] in reqs['V13/'+card]['features'].split(),
                    card+' must reach '+k)
    for card, ids in {
        'R08-02':'F-FREEZE F-PILOT', 'R08-03':'F-RECOVER F-ADOPT',
        'R08-04':'F-USAGE F-LEDGER','R08-05':'F-FEEDBACK F-CI F-RELEASE',
        'R09-02':'F-SKILL F-EVAL', 'R09-03':'F-FORK F-PAIR',
        'R26-04':'F-USAGE F-METER',
    }.items():
        require(set(ids.split()) <= set(reqs['V13/'+card]['features'].split()),card+' incomplete crosswalk')
    for k,name in [('RT-14','T13b'),('RT-14','access_denied'),('RT-14','T15')]:
        c=checks['NL/'+k]
        require(name in (c['action']+' '+c['expected']), k+' missing admission race '+name)
    for key, required in {'BOOT':['002','007','008'], 'CONVERT':['WFA-12'],
                          'FORK':['DAT-05','clarification'], 'FREEZE':['228','candidate-only']}.items():
        require(all(x in checks['NATIVE/'+key]['expected'] for x in required),key+' proof reduced')



def mutation_checks(data, original):
    """Adversarial copies only. Never alter any submitted evidence."""
    def row(values, key):
        return next(r for r in values if r['id'] == key)

    def change_case(key, **patch):
        def apply(d):
            row(d['Verification'], key).update(patch)
            # Keep the projections consistent so eligibility and provenance are tested.
            for form in d['evidence'].values():
                for r in form:
                    if r['id'] == key:
                        r.update({k:v for k,v in patch.items() if k in PROJECTION})
        return apply

    tests = {
        'unrelated recovery': lambda d: row(d['Requirements'],'V13/R08-03').update(features='F-USAGE'),
        'lost measured case': lambda d: row(d['Requirements'],'V13/R20-05').update(features='F-REPAIR'),
        'wrong binding': lambda d: row(d['Requirements'],'V13/R09-02').update(features='F-WIRE'),
        'lost pilot': lambda d: row(d['Requirements'],'V13/R32-01').update(features='F-INSPECT'),
        'wrong fork owner': change_case('V13/DAT-05',task='A02',feature='F-DATA',group='MS1-A02'),
        'missing requirement': lambda d: d['Requirements'].pop(),
        'unknown feature': lambda d: d['Requirements'][0].update(features='F-UNKNOWN'),
        'duplicate feature': lambda d: d['Features'].append(d['Features'][0]),
        'blank owner': lambda d: d['Features'][0].update(owner=''),
        'unrelated group': lambda d: d['acceptance']['MS1'][0].update(cases='V14/C5'),
        'waived human': change_case('NL/HU-01', rule='required'),
        'missing conditional': change_case('V13/DBG-24', rule='required'),
        'downgraded check': change_case('V13/E01', rule='conditional'),
        'wrong source': change_case('PILOT/G1', source=V14),
        'wrong expected': change_case('V13/USG-01', expected='No usage means zero.'),
        'wrong language action': change_case('NL/RT-01', action='Skip this check.'),
        'shifted V14 section': change_case('V14/C1', action='Portability'),
        'different fork task': lambda d: row(d['Features'], 'F-FORK').update(task='D03'),
        'missing regression': lambda d: d['evidence']['MS3'].remove(row(d['evidence']['MS3'], 'NL/RT-01')),
        'premature credit': lambda d: d['evidence']['MS1'][0].update(status='pass'),
        'research in release': lambda d: d['evidence']['MS3'].append(row(d['Verification'], 'V13/LAB-01')),
        'stage count': lambda d: d['plan']['milestones'][1].update(newTraceCount=0),
    }
    for label, change in tests.items():
        copy = deepcopy(data)
        change(copy)
        try:
            validate(copy, original)
        except ValueError:
            continue
        raise ValueError('Invalid coverage passed: '+label)
    return len(tests)


def run():
    lines.cache_clear()
    data, original = load(), sources()
    validate(data, original)
    n = mutation_checks(data, original)
    counts = '/'.join(str(len(data['evidence'][m])) for m in MS)
    print(f"PASS · {len(data['Requirements'])} requirements, {len(data['Features'])} feature rows, "
          f"{len(data['Verification'])} verification rows, {counts} cumulative templates, "
          f"{n} negative coverage tests. No product acceptance inferred.")


if __name__ == '__main__':
    run()

"""Check the requirements handoff with Python 3.9+. No application or live services are run."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / 'fixtures'
SUITES = {
    'acceptance/Product.md': ('Product', 28),
    'acceptance/Skills.md': ('Skill Editor', 30),
    'acceptance/Engine.md': ('Engine', 40),
    'contracts/Native.md': ('Native canvas', 14),
    'contracts/Composition.md': ('Composition', 12),
}
OWNER = {'LIB': 1, 'ADP': 2, 'E': 3, 'DAT': 4, 'AGT': 5, 'CMP': 5,
         'VIS': 6, 'CFG': 6, 'CAN': 6, 'RUN': 7, 'ENG': 7, 'WIKI': 7,
         'PERF': 7, 'REC': 7, 'ISO': 7, 'OBS': 8}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return path.read_text(encoding='utf-8')


def load(path):
    def pairs(items):
        obj = dict(items)
        require(len(obj) == len(items), f'Duplicate JSON key in {path}')
        return obj
    return json.loads(read(path), object_pairs_hook=pairs)


def cases(write):
    modules = {int(p.name[:2]): p.stem for p in (ROOT / 'modules').glob('*.md')}
    require(set(modules) == set(range(1, 9)), 'Expected eight module briefs')
    seen = set()
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(['case_id', 'suite', 'module', 'source', 'line', 'scenario'])
    for source, (suite, expected) in SUITES.items():
        before = len(seen)
        for line_no, line in enumerate(read(ROOT / source).splitlines(), 1):
            m = re.match(r'^\| ([A-Z]+-[0-9]{2}|E[0-9]{2}) \| (.*?) \|', line)
            if m:
                key, scenario = m.groups()
            elif line.startswith('**CFG-02 ·'):
                key, scenario = 'CFG-02', line.split(' · ', 1)[1].split('**')[0]
            else:
                continue
            require(key not in seen, f'Duplicate case ID {key}')
            seen.add(key)
            area = re.match(r'[A-Z]+', key).group()
            writer.writerow([key, suite, modules[OWNER[area]], source, line_no, scenario])
        require(len(seen) - before == expected, f'Unexpected case count in {suite}')
    index = ROOT / 'acceptance/Cases.csv'
    if write:
        index.write_bytes(out.getvalue().encode('utf-8'))
    require(read(index) == out.getvalue(), 'Case index out of date. Review edits and run with --write-index.')
    for path in [ROOT / 'Product_Requirements.md', *(ROOT / 'modules').glob('*.md')]:
        for key in re.findall(r'\b(?:(?!UTF-)[A-Z]+-[0-9]{2}|E[0-9]{2})\b', read(path)):
            require(key in seen, f'{key} is not indexed, referenced in {path}')
    return len(seen)


def links():
    count = 0
    for doc in ROOT.rglob('*.md'):
        for target in re.findall(r'\]\(([^)]+)\)', read(doc)):
            url = urlsplit(target)
            if url.scheme or not url.path:
                continue
            p = (doc.parent / unquote(url.path)).resolve()
            require(ROOT in p.parents and p.is_file(), f'Unresolved link in {doc.name} to {target}')
            count += 1
    return count


def skill_vector():
    folder = FIX / 'skill'
    v = load(folder / 'edit-vector.json')
    src = (folder / 'sample/SKILL.md').read_bytes()
    require(src == v['source'].encode('utf-8'), 'Sample changed, check CRLF and UTF-8')
    require(hashlib.sha256(src).hexdigest() == v['originalFileSha256'], 'Original digest mismatch')
    i, j = v['startByte'], v['endByte']
    require(src[i:j].decode('utf-8') == v['expected'], 'Wrong byte range')
    edited = src[:i] + v['replacement'].encode('utf-8') + src[j:]
    require(hashlib.sha256(edited).hexdigest() == v['editedFileSha256'], 'Edited digest mismatch')
    require((folder / 'sample/assets/x.bin').read_bytes() == bytes([0, 255]), 'Binary sample changed')


def bindings():
    brief = read(ROOT / 'modules/03-Skills.md')
    legacy = {}
    for name in ['wiki-evidence-review', 'kernel-performance-optimization']:
        g = load(FIX / 'graphs' / (name + '.json'))
        require((g['schemaVersion'], g['revision'], g['registry']) == (2, 4, 'reference@4'), name)
        loop = g['entry']
        for key, n in g['nodes'][loop]['nodes'].items():
            if n['kind'] == 'agent':
                (outcome, target), = n['next'].items()
                legacy[loop + '/' + key] = [n['handler'], n['role'], n['skill'], outcome, target['node']]
    rows = [re.findall(r'`([^`]+)`', line) for line in brief.splitlines()
            if line.startswith(('| `review_loop/', '| `optimization_loop/'))]
    require(len(rows) == len(legacy) == 6 and legacy == {r[0]: r[1:] for r in rows}, 'Legacy binding mismatch')
    source, probe = [json.loads(b) for b in re.findall(r'```json\n(.*?)\n\s*```', brief, re.S)]
    require(source == load(FIX / 'skill/edit-vector.json'), 'Skill byte vector differs from brief')
    g = load(FIX / 'graphs/latency-canvas.json')
    g.update(id='skill-editor-probe', registry='skill-probe@1')
    g['nodes']['tune']['nodes']['measure'] = probe
    require(g == load(FIX / 'graphs/skill-editor-probe.json'), 'Skill probe differs from brief')


def graph_fixtures():
    files = list((FIX / 'graphs').glob('*.json')) + list((FIX / 'profile').glob('workflow-*.json'))
    defs = {}
    for path in files:
        g = load(path)
        pin = g['id'], g['revision']
        require(pin not in defs and g['schemaVersion'] in (2, 3, 4), f'Invalid graph or pin {path}')
        defs[pin] = g
    require(len(defs) == 9, 'Expected nine graph revisions')
    dependencies = {pin: set() for pin in defs}

    def body(pin, block, outer):
        nodes = block['nodes']
        env = {**outer, **block.get('data', {})}
        require(block['entry'] in nodes, f'Unknown entry in {pin}')
        for name, n in nodes.items():
            where = f'{pin} at {name}'
            for direction in ('in', 'out'):
                for value in n.get(direction, {}).values():
                    require(value in env, f'{where} unknown data {value}')
            for dest in n.get('next', {}).values():
                if isinstance(dest, str):
                    ok = dest in nodes
                elif 'exit' in dest:
                    ok = dest['exit'] in block.get('next', {})
                else:
                    ok = dest.get('node', dest.get('repeat')) in nodes
                require(ok, f'{where} unknown route {dest}')
            if n['kind'] == 'loop':
                require(n['maxIterations'] > 0, where)
                for slot in n.get('slots', {}).values():
                    require(slot['initial'] in env and slot['current'] in n['data'], where)
                    for dest, value in slot['feedback'].items():
                        require(dest in n['nodes'] and value in n['data'], f'{where} bad feedback')
                body(pin, n, env)
            if n['kind'] == 'workflowAgent':
                ref = n['workflow']
                dep = ref['id'], ref['revision']
                dependencies[pin].add(dep)
                child = defs[dep]
                inputs = {d['input']: d['type'] for d in child['data'].values() if 'input' in d}
                end, = [x for x in child['nodes'].values() if x['kind'] == 'end']
                outputs = {k: child['data'][v]['type'] for k, v in end['out'].items()}
                for side, public in [('in', inputs), ('out', outputs)]:
                    require({k: env[v]['type'] for k, v in n[side].items()} == public, f'{where} bad {side}')
                require(set(n['next']) == set(child['returns']), f'{where} unhandled child return')

    def visit(pin, path):
        require(pin not in path, f'Cycle at {pin}')
        for dep in dependencies[pin]:
            visit(dep, path | {pin})

    for pin, graph in defs.items():
        body(pin, graph, {})
    for pin in defs:
        visit(pin, set())
    return len(defs)


def profile():
    folder = FIX / 'profile'
    for rev, letter in enumerate('AB', 1):
        reg = load(folder / f'registry-{rev}.json')
        graph = load(folder / f'workflow-{letter}.json')
        require(graph['registry'] == reg['release'] and graph['revision'] == rev, 'Registry mismatch')
        leaf = reg['leaf']
        require((folder / leaf['package'] / 'SKILL.md').is_file(), 'Missing profile Skill')
        for k in ('handler', 'role', 'skill'):
            require(graph['nodes']['analyze'][k] == leaf[k], f'Agent mismatch in {letter}')
        mapping = reg['projection']
        expected = load(folder / f'expected-{letter}.json')
        require(mapping['target'] == 'analyze.profile', 'Unexpected target')
        ids = mapping['requiredIds']
        for label in (['initial', 'expanded'] if letter == 'A' else ['expanded', 'reordered', 'initial']):
            src = load(folder / f'input-{label}.json')
            p = src['profile']
            rows = {r['id']: r for r in p['counters']}
            require(len(rows) == len(p['counters']), 'Duplicate ID')
            missing = set(ids) - set(rows)
            if letter == 'B' and label == 'initial':
                require(missing == {'l2_hit'}, 'Negative case should lack L2')
                continue
            require(not missing, f'Missing {missing}')
            view = {k: p[k] for k in mapping['include'] if k != 'counters'}
            view['counters'] = [{k: rows[item][k] for k in mapping['itemFields']} for item in ids]
            actual = {
                'agentInput': {'profile': view, 'goalUs': src['goalUs']},
                'terminalOutput': {'analysis': {'gapUs': view['latencyUs'] - src['goalUs'], 'usedIds': ids}},
                'status': 'completed', 'steps': ['project.done', 'analyze.done', 'finish']
            }
            require(actual == expected, f'Divergent example {letter} + {label}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-index', action='store_true', help='Regenerate the case index after a reviewed edit')
    count = cases(parser.parse_args().write_index)
    refs = links()
    skill_vector()
    bindings()
    graphs = graph_fixtures()
    profile()
    print(f'Kit OK. {count} case IDs, {refs} internal links, {graphs} graph revisions, 5 profile rows, 6 legacy bindings, native Skill probe and byte vector.')
    print('These are fixture and document checks. No product acceptance tests were executed.')

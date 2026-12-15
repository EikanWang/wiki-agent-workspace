"""Check cumulative trace receipts for one candidate. This tool never approves a release."""

import argparse
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
MILESTONES = ('MS1', 'MS2', 'MS3')
IDENTITY = ('id', 'feature', 'firstDue', 'task', 'group', 'rule', 'expected')
RESULT = ('status', 'actual', 'buildSha256', 'catalogSha256', 'evidenceRef',
          'artifactSha256', 'reviewer', 'observedAtUtc', 'exclusionRef')
COLUMNS = IDENTITY + RESULT
MIRRORED = ('status', 'actual', 'reviewer', 'observedAtUtc', 'exclusionRef')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value, label):
    require(isinstance(value, str) and re.fullmatch('[0-9a-fA-F]{64}', value),
            f'{label} must be a SHA-256 hex digest')
    return value.lower()


def read_rows(path, *, register=False):
    records = {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        columns = next(reader, [])
        valid = (set(IDENTITY) <= set(columns) and len(columns) == len(set(columns))
                 if register else columns == list(COLUMNS))
        require(valid, f'{path.name} has incorrect columns')
        for values in reader:
            require(len(values) == len(columns), f'{path.name} line {reader.line_num} has incorrect width')
            row = dict(zip(columns, values))
            key = row['id']
            require(key.strip() and key not in records, f'{path.name} blank or duplicate ID {key!r}')
            records[key] = row
    require(records, f'{path.name} has no checks')
    return records


def scope(stage):
    """Detect a reduced, stale or otherwise inconsistent local template."""
    original = read_rows(ROOT / 'milestones' / stage / 'TraceEvidence.csv')
    registry = read_rows(ROOT / 'trace/Verification.csv', register=True)
    due = MILESTONES[:MILESTONES.index(stage) + 1]
    require(original.keys() == {k for k, r in registry.items() if r['firstDue'] in due},
            f'{stage} template does not cover exactly the cumulative verification scope')
    for key, spec in original.items():
        require(all(spec[f].strip() and spec[f] == registry[key][f] for f in IDENTITY)
                and spec['rule'] in ('required', 'human', 'conditional')
                and spec['status'] == 'unverified' and not any(spec[f] for f in RESULT[1:]),
                f'{key} invalid source template')
    return original


def local_file(submission, key, ref):
    require(isinstance(ref, str) and ref == ref.strip() and not PureWindowsPath(ref).anchor
            and not any(c in ref for c in ('\\', ':', '\x00', '\n', '\r'))
            and not any(p in ('', '.', '..') or p.endswith((' ', '.')) for p in ref.split('/')),
            f'{key} needs a local, relative receipt path')
    path = submission.parent
    for part in ref.split('/'):
        path = path / part
        require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)(),
                f'{key} receipt path contains a link or junction')
    path = path.resolve(strict=True)
    require(path.is_relative_to(submission.parent) and path.is_file() and path.stat().st_size
            and not path.samefile(submission), f'{key} needs a distinct non-empty local receipt')
    return path


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'Duplicate JSON field or check identifier')
        result[key] = value
    return result


def check_time(key, stamp):
    require(re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|\+00:00)', stamp),
            f'{key} observedAtUtc needs an explicit UTC timestamp')
    try:
        datetime.fromisoformat(stamp)
    except ValueError as exc:
        raise ValueError(f'{key} invalid observedAtUtc') from exc


def check_indices(submission, entries, stage, build, catalog):
    indices = {}
    for key, row in entries.items():
        index = local_file(submission, key, row['evidenceRef'])
        indices.setdefault(index, {})[key] = row
    excluded_paths = {(p.stat().st_dev, p.stat().st_ino) for p in indices}
    artifacts = {}
    usages = {}
    for index, linked in indices.items():
        raw = index.read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        for key, row in linked.items():
            require(digest(row['artifactSha256'], key + ' artifactSha256') == actual,
                    f'{key} receipt digest mismatch')
        receipt = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_keys)
        require(isinstance(receipt, dict) and receipt.get('milestone') == stage
                and digest(receipt.get('buildSha256'), 'Receipt build') == build
                and digest(receipt.get('catalogSha256'), 'Receipt catalog') == catalog,
                f'{index.name} mismatched candidate or milestone')
        rows = receipt.get('rows')
        require(isinstance(rows, dict) and rows.keys() == linked.keys(),
                f'{index.name} receipt IDs must match all and only the referencing rows')
        for key, row in linked.items():
            item = rows[key]
            require(isinstance(item, dict) and all(item.get(f) == row[f] for f in MIRRORED),
                    f'{key} receipt observation or decision does not match CSV')
            if row['rule'] == 'human':
                actors = [item.get(f) for f in ('participantRef', 'observerRef')]
                require(all(isinstance(x, str) and x.strip() for x in actors)
                        and actors[0].strip() != actors[1].strip(),
                        f'{key} needs distinct participant and observer references')
            evidence = item.get('artifacts')
            require(isinstance(evidence, list) and evidence, f'{key} missing supporting artifacts')
            for desc in evidence:
                require(isinstance(desc, dict), f'{key} invalid artifact descriptor')
                path = local_file(submission, key, desc.get('path'))
                if path not in artifacts:
                    stat = path.stat()
                    require((stat.st_dev, stat.st_ino) not in excluded_paths,
                            f'{key} an index is not a supporting artifact')
                    with path.open('rb') as stream:
                        artifacts[path] = hashlib.file_digest(stream, 'sha256').hexdigest()
                require(digest(desc.get('sha256'), key + ' supporting digest') == artifacts[path],
                        f'{key} supporting artifact digest mismatch')
                loc=desc.get('locator','')
                require(isinstance(loc,str) and ('locator' not in desc or loc.strip()),
                        f'{key} invalid locator')
                usages.setdefault(artifacts[path],[]).append((key,loc.strip()))
    # The same content can be copied to a second path. Group by actual bytes.
    for uses in usages.values():
        if len({k for k,_ in uses})>1:
            for key,loc in uses:
                require(loc, f'{key} shared evidence needs a locator')


def validate(stage, build, catalog, submitted_file, *, candidate_only=False):
    require(not candidate_only or stage == 'MS1', '--candidate-only applies to MS1 U01 only')
    require(stage in MILESTONES, 'Unknown milestone')
    build = digest(build, 'build')
    catalog = digest(catalog, 'catalog')
    template = ROOT / 'milestones' / stage / 'TraceEvidence.csv'
    submission = Path(submitted_file).resolve(strict=True)
    require(submission.is_file() and not submission.samefile(template), 'Use a completed copy of the template')
    original = scope(stage)
    entries = read_rows(submission)
    missing = sorted(original.keys() - entries.keys())
    extra = sorted(entries.keys() - original.keys())
    require(not missing and not extra, f'Missing IDs {missing}. Extra IDs {extra}.')
    excluded = 0
    reviewed = {}
    for key, spec in original.items():
        row = entries[key]
        for field in IDENTITY:
            require(row[field] == spec[field], f'{key} changed {field}')
        if candidate_only and spec['rule'] == 'human':
            require(row == spec, f'{key} U01 must leave human rows unverified and otherwise blank')
            continue
        reviewed[key] = row
        if row['status'] == 'excluded':
            require(spec['rule'] == 'conditional' and row['exclusionRef'].strip(),
                    f'{key} needs a conditional rule and an exclusion citation')
            excluded += 1
        else:
            require(row['status'] == 'pass' and row['exclusionRef'] == '',
                    f'{key} unresolved status or unexpected exclusion reference')
        for field in ('actual', 'reviewer', 'evidenceRef'):
            require(row[field].strip(), f'{key} missing {field}')
        require(digest(row['buildSha256'], key + ' buildSha256') == build, f'{key} wrong build')
        require(digest(row['catalogSha256'], key + ' catalogSha256') == catalog, f'{key} wrong catalog')
        check_time(key, row['observedAtUtc'])
    if candidate_only:
        require(len(reviewed) == 228 and len(entries) == 232 and not excluded,
                'U01 requires 228 technical receipts and four pending human rows')
    check_indices(submission, reviewed, stage, build, catalog)
    return len(reviewed), excluded


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('milestone', choices=MILESTONES)
    parser.add_argument('--build', required=True)
    parser.add_argument('--catalog', required=True)
    parser.add_argument('--file', required=True, type=Path)
    parser.add_argument('--candidate-only', action='store_true',
                        help='Check MS1 U01 technical rows with all human rows still blank')
    args = parser.parse_args(argv)
    try:
        total, excluded = validate(args.milestone, args.build, args.catalog, args.file,
                                   candidate_only=args.candidate_only)
    except (ValueError, csv.Error, OSError, RuntimeError) as exc:
        print(f'INCOMPLETE {args.milestone} trace receipts. {exc}', file=sys.stderr)
        return 1
    if args.candidate_only:
        print(f'MS1 U01 only. Technical receipt structure verified for {total} rows. '
              'Four human rows are pending. MS1 remains open and MS2 stays locked.')
        return 0
    print(f'{args.milestone} receipt structure verified for {total} rows. '
          f'{excluded} conditional exclusions require review. '
          'Human verification and a separate owner decision are still required.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


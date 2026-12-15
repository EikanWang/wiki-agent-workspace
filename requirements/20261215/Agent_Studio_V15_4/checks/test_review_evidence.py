"""Temporary synthetic registers only. No application or participant results are written."""
from contextlib import redirect_stderr, redirect_stdout
import csv
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import review_evidence as checker
else:
    import review_evidence as checker


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, records, fields=checker.COLUMNS):
    with path.open('w', encoding='utf-8-sig', newline='') as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def attach_index(root, stage, records, name='receipt.json', modify=None):
    """A disposable example of a shared receipt and a shared local artifact."""
    report = root / 'observations.txt'
    observations = json.dumps({r['id']: r['actual'] for r in records}, ensure_ascii=False)
    report.write_bytes(observations.encode())
    index = root / name
    receipt = dict(milestone=stage, buildSha256=records[0]['buildSha256'],
                   catalogSha256=records[0]['catalogSha256'], rows={})
    for r in records:
        item = {k: r[k] for k in checker.MIRRORED}
        if r['rule'] == 'human':
            item.update(participantRef='example-actor', observerRef='example-observer')
        item.update(artifacts=[dict(path=report.name, sha256=sha(observations.encode()),
                                    locator=r['id'])])
        receipt['rows'][r['id']] = item
    if modify:
        modify(receipt)
    index.write_bytes(json.dumps(receipt).encode())
    for r in records:
        r.update(evidenceRef=name, artifactSha256=sha(index.read_bytes()))
    return index


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(checker, 'ROOT', root))
        self.template = root / 'milestones/MS2/TraceEvidence.csv'
        self.template.parent.mkdir(parents=True)
        self.file = root / 'submission/trace.csv'
        (self.file.parent / 'receipts').mkdir(parents=True)
        self.build = sha(b'synthetic build')
        self.catalog = sha(b'synthetic catalog')
        self.args = ['MS2', '--build', self.build, '--catalog', self.catalog, '--file', str(self.file)]
        blank, self.records = [], []
        for idx, rule in enumerate(('required', 'human', 'conditional')):
            row = dict.fromkeys(checker.COLUMNS, '')
            row.update(id='TEST-' + str(idx), feature='fixture', firstDue='MS2' if idx == 2 else 'MS1',
                       task='T', group='G', rule=rule, expected='Pinned, unchanged\nµs', status='unverified')
            blank.append(row)
            self.records.append(dict(row, status='pass', actual='reviewed,\nsynthetic',
                                     buildSha256=self.build, catalogSha256=self.catalog,
                                     reviewer='test', observedAtUtc='2026-12-14T00:00:00Z'))
        save(self.template, blank)
        self.registry = root / 'trace/Verification.csv'
        self.registry.parent.mkdir(parents=True)
        save(self.registry, blank)
        self.index = attach_index(self.file.parent, 'MS2', self.records)

    def validate(self, records):
        save(self.file, records)
        return checker.validate('MS2', self.build, self.catalog, self.file)

    def test_cli_and_cumulative_scope(self):
        save(self.file, reversed(self.records))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(checker.main(self.args), 0)
        self.assertIn('separate owner decision', output.getvalue())
        save(self.file, self.records[1:])
        with redirect_stderr(io.StringIO()):
            self.assertNotEqual(checker.main(self.args), 0)

    def test_full_pass_and_conditional_exclusion(self):
        self.assertEqual(self.validate(self.records), (3, 0))
        self.records[2].update(status='excluded', exclusionRef='rule 1',
                               observedAtUtc='2026-12-14T01:00:00.170+00:00')
        attach_index(self.file.parent, 'MS2', self.records)
        self.assertEqual(self.validate(self.records), (3, 1))
        for field in ('exclusionRef', 'actual', 'artifactSha256', 'reviewer', 'catalogSha256'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.validate(self.records[:2] + [dict(self.records[2], **{field: ''})])

    def test_missing_human_duplicate_extra(self):
        a, b, c = self.records
        for variant in ([a,c], [a,b,c,b], [a,b,c,dict(c,id='EXTRA')]):
            with self.assertRaises(ValueError):
                self.validate(variant)

    def test_failed_status_and_improper_exclusions(self):
        for status in ('fail', 'blocked', 'unverified', 'unknown', 'PASS', ''):
            with self.subTest(status=status), self.assertRaises(ValueError):
                self.validate([dict(self.records[0], status=status)] + self.records[1:])
        for i in (0, 1):
            rows = self.records.copy()
            rows[i] = dict(rows[i], status='excluded', exclusionRef='rule 1')
            with self.assertRaises(ValueError):
                self.validate(rows)
        with self.assertRaises(ValueError):
            self.validate([dict(self.records[0], exclusionRef='rule 1')] + self.records[1:])

    def test_altered_template_fields_and_bad_receipts(self):
        changes = [(k,'other') for k in checker.IDENTITY]
        changes += [('reviewer', ' '), ('actual', ''), ('buildSha256', self.catalog),
                    ('catalogSha256', self.build), ('artifactSha256', self.build),
                    ('observedAtUtc', '2026-02-30T12:00:00Z'), ('observedAtUtc', '2026-02-01T12:00:00')]
        for key, value in changes:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate([dict(self.records[0], **{key:value})] + self.records[1:])

    def test_receipt_content_and_path(self):
        for ref in ('/tmp/x', '../x', 'C:/x', 'https://example.test/e', 'receipts', 'missing', 'trace.csv'):
            with self.subTest(ref=ref), self.assertRaises((OSError, ValueError)):
                self.validate([dict(self.records[0], evidenceRef=ref)] + self.records[1:])
        artifact = self.file.parent / self.records[1]['evidenceRef']
        artifact.write_bytes(b'Changed after review')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.validate(self.records)
        artifact.write_bytes(b'')
        self.records[1]['artifactSha256'] = sha(b'')
        with self.assertRaisesRegex(ValueError, 'non-empty'):
            self.validate(self.records)

    def test_different_receipts_for_same_run(self):
        # The independent summaries coexist. A shared source is tested above.
        for i, row in enumerate(self.records):
            folder = self.file.parent / f'case{i}'
            folder.mkdir()
            report = folder / 'report.txt'
            report.write_text(row['id']+' '+row['actual'],encoding='utf-8')
            def bind(payload):
                item = payload['rows'][row['id']]
                item['artifacts'] = [dict(path=f'case{i}/report.txt', sha256=sha(report.read_bytes()))]
            attach_index(self.file.parent, 'MS2', [row], name=f'case{i}/index.json', modify=bind)
        self.assertEqual(self.validate(self.records), (3, 0))

    def test_shared_receipt_needs_a_location_for_each_observation(self):
        for loc in ['',None,99,'   ']:
            def move(data):
                data['rows']['TEST-0']['artifacts'][0]['locator']=loc
            attach_index(self.file.parent,'MS2',self.records,modify=move)
            with self.assertRaisesRegex(ValueError,'locator'):
                self.validate(self.records)

    def test_copy_of_shared_report_is_still_shared(self):
        def copy(data):
            original=self.file.parent/'observations.txt'
            (self.file.parent/'another.txt').write_bytes(original.read_bytes())
            item=data['rows']['TEST-1']['artifacts'][0]
            item['path']='another.txt'
            item.pop('locator')
        attach_index(self.file.parent,'MS2',self.records,modify=copy)
        with self.assertRaisesRegex(ValueError,'shared evidence needs a locator'):
            self.validate(self.records)

    def test_unrelated_bytes_cannot_substitute_for_index(self):
        for content in [b'Unrelated text', b'{}', b'{"rows": {}, "rows": {}}']:
            self.index.write_bytes(content)
            for row in self.records:
                row['artifactSha256'] = sha(content)
            with self.assertRaises(ValueError):
                self.validate(self.records)

    def test_index_candidate_and_exact_membership(self):
        for change in [
            lambda d: d.update(milestone='MS1'),
            lambda d: d.update(buildSha256=self.catalog),
            lambda d: d.update(catalogSha256=self.build),
            lambda d: d['rows'].pop('TEST-1'),
            lambda d: d['rows'].update(unknown={}),
            lambda d: d['rows']['TEST-0'].update(actual='different'),
            lambda d: d['rows']['TEST-1'].update(status='blocked'),
            lambda d: d['rows']['TEST-2'].update(exclusionRef='unsupported'),
            lambda d: d['rows']['TEST-1'].pop('participantRef'),
            lambda d: d['rows']['TEST-1'].update(observerRef='example-actor'),
        ]:
            attach_index(self.file.parent, 'MS2', self.records, modify=change)
            with self.assertRaises(ValueError):
                self.validate(self.records)

    def test_artifact_digest_and_confinement(self):
        report = self.file.parent / 'observations.txt'
        report.write_text('Altered')
        with self.assertRaisesRegex(ValueError, 'supporting artifact digest mismatch'):
            self.validate(self.records)
        for files in [[], [{}], [dict(path='observations.txt', sha256=self.build)],
                      [dict(path='../elsewhere', sha256=self.build)],
                      [dict(path='receipt.json', sha256=self.build)],
                      [dict(path='https://invalid', sha256=self.build)],
                      [dict(path='trace.csv', sha256=self.build)]]:
            def amend(d):
                d['rows']['TEST-2']['artifacts'] = files
            attach_index(self.file.parent, 'MS2', self.records, modify=amend)
            with self.assertRaises((OSError, ValueError)):
                self.validate(self.records)

    def test_source_template_cannot_drop_a_required_row(self):
        source = checker.read_rows(self.template)
        source.pop('TEST-1')
        save(self.template, source.values())
        with self.assertRaisesRegex(ValueError, 'cumulative verification scope'):
            self.validate(self.records[::2])

    def test_headers_and_source_integrity(self):
        save(self.file, self.records, checker.COLUMNS + ('extra',))
        with self.assertRaises(ValueError):
            checker.validate('MS2', self.build, self.catalog, self.file)
        save(self.template, self.records)
        with self.assertRaises(ValueError):
            self.validate(self.records)


class HandoffTests(unittest.TestCase):
    def test_u01_never_substitutes_for_the_human_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = root / 'TraceEvidence.csv'
            source = checker.ROOT / 'milestones/MS1/TraceEvidence.csv'
            template = checker.read_rows(source)
            human = [r for r in template.values() if r['rule'] == 'human']
            build, catalog = sha(b'synthetic build'), sha(b'synthetic catalog')
            tech = [dict(r, status='pass', actual='Synthetic test only',
                         buildSha256=build, catalogSha256=catalog,
                         reviewer='synthetic', observedAtUtc='2026-12-14T00:00:00Z')
                    for r in template.values() if r['rule'] != 'human']
            attach_index(root, 'MS1', tech)
            save(copy, tech + human)
            args = ['MS1', '--file', str(copy), '--build', build, '--catalog', catalog]
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(checker.main(args + ['--candidate-only']), 0)
            self.assertIn('228 rows', output.getvalue())
            self.assertIn('MS2 stays locked', output.getvalue())
            with redirect_stderr(io.StringIO()):
                self.assertNotEqual(checker.main(args), 0)
            for stage in ('MS2', 'MS3'):
                with self.assertRaisesRegex(ValueError, 'MS1 U01 only'):
                    checker.validate(stage, build, catalog, copy, candidate_only=True)
            for rows in [tech, tech[1:] + human,
                         tech + [dict(human[0], status='pass')] + human[1:],
                         tech + [dict(human[0], actual='premature')] + human[1:],
                         [dict(tech[0], status='unverified')] + tech[1:] + human]:
                save(copy, rows)
                with self.assertRaises(ValueError):
                    checker.validate('MS1', build, catalog, copy, candidate_only=True)

    def test_cumulative_templates_with_disposable_copies(self):
        # Never write back to the distributed templates or the application.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = root / 'TraceEvidence.csv'
            previous = set()
            for stage in checker.MILESTONES:
                source = checker.ROOT / 'milestones' / stage / 'TraceEvidence.csv'
                template = checker.read_rows(source)
                self.assertTrue(previous <= template.keys())
                previous = set(template)
                build, catalog = sha(stage.encode()), sha(b'synthetic catalog')
                save(copy, template.values())
                with self.assertRaisesRegex(ValueError, 'unresolved status'):
                    checker.validate(stage, build, catalog, copy)
                records = [dict(r, status='pass', actual='Synthetic test only',
                                buildSha256=build, catalogSha256=catalog,
                                reviewer='synthetic', observedAtUtc='2026-12-14T00:00:00Z')
                           for r in template.values()]
                attach_index(root, stage, records)
                save(copy, records)
                self.assertEqual(checker.validate(stage, build, catalog, copy), (len(template), 0))


if __name__ == '__main__':
    unittest.main()

# Reproduce the V13.7 checks

Extract the entire ZIP. Use CPython 3.12 with SQLite 3.37 or newer and Node.js 20 or newer. The verification scripts use the standard libraries. Run the commands in a disposable copy. No API key, cloud account or GPU is needed. All commands below start at the archive root and work in the order shown.

## Single command

From the ZIP root run `python3 -B checks/verify_handoff.py` or `py -3.12 -B checks/verify_handoff.py` in PowerShell. Append `--json` to emit a machine-readable result. The command checks the inventory before running the bundled suites. The first failing step returns a nonzero status. Keep the output outside this handoff. Run again after fixing the failure. A passing result applies to the extracted files only.

The steps below also allow a single suite to be repeated. Use the CPython 3.12 interpreter for each command. On Windows substitute `py -3.12` for `python3`. The Node programs run in a local process. Actual browser and OS coverage is recorded in the review report.

## Integrity and documentation

```sh
python3 -B checks/integrity.py
```

This verifies the packaged SHA-256 list, page identities, source row locations, drill names, demo pages, expected observations and input paths. It also verifies the two source digests used in E25. A local checksum confirms internal consistency. Authenticity requires a trusted original archive.

## Editor and guide

```sh
cd checks
node verify16.cjs
node route20.cjs
node logic16.test.cjs ../pages/guide.js ../pages/data.js
node --test tests/composite.test.cjs tests/debugger.test.cjs tests/editor16.test.cjs tests/replay16.test.cjs tests/runtime16.test.cjs tests/edit17.test.cjs tests/exec17.test.cjs tests/trace17.test.cjs tests/editor18.test.cjs tests/engine18.test.cjs tests/replay18.test.cjs tests/editor19.test.cjs tests/engine19.test.cjs tests/replay19.test.cjs tests/editor20.test.cjs tests/engine20.test.cjs tests/replay20.test.cjs
cd ..
```

The first three programs exercise the guide with a small DOM test double. The final command runs the engine, replay and editor suites against the source beside them. The guide embeds those scripts and styles in Studio.html, including an offline export adapter. For browser checks use the packaged pages/Studio.html or the Open Studio button in index.html.

## Local foundation, loaders and delivery contracts

```sh
cd V13
python3 -B tools/check_greenfield.py
python3 -B tools/check_foundation16.py
python3 -B tools/check_regression17.py
python3 -B tools/check_regression18.py
python3 -B tools/check_regression19.py
python3 -B tools/check_regression20.py
python3 -B tools/check_conversion.py
python3 -B tools/check_pilot.py
python3 -B tools/card_probe.py
python3 -B tools/check_usage.py
cd reference
python3 -B -m unittest -v test_model test_recovery test_join test_regression17 test_regression18 test_regression19 test_regression20
cd ../..
```

See [the review report](../V13/REPORT.md) and the files in logs/. Keep product evidence separate. The guide uses illustrative scenarios and these commands do not run an installed M1–M6 product.

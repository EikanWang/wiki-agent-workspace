"""Recheck this extracted edition without installing the application."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
V = ROOT / "V13"
CHECKS = ROOT / "checks"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit one JSON result to stdout")
    args = parser.parse_args()
    report = {"edition":"13.7","handoff":"failed","product":"unverified",
              "python":sys.version.split()[0],"sqlite":sqlite3.sqlite_version,"steps":[]}
    def done(error=None):
        if error:
            report["error"]=error
        else:
            report["handoff"]="passed"
        if args.json:
            print(json.dumps(report,ensure_ascii=True))
        elif error:
            print("FAILED - "+error, file=sys.stderr)
        else:
            print("PASS - %d checks on the supplied handoff. Product acceptance remains unverified."%len(report["steps"]))
        return int(bool(error))
    if sys.version_info[:2] != (3,12) or sqlite3.sqlite_version_info < (3,37,0):
        return done("Use Python 3.12 with SQLite 3.37 or newer.")
    node=shutil.which("node")
    if not node:
        return done("Node.js 20 or newer must be on PATH for reproduction.")
    py=[sys.executable,"-B"]
    env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1","PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8","NO_COLOR":"1"}
    for key in ("STUDIO_DB","PYTHONPATH","NODE_OPTIONS","FORCE_COLOR"):
        env.pop(key,None)
    try:
        version=subprocess.check_output([node,"--version"],env=env,timeout=15,text=True).strip()
        report["node"]=version
        if int(version.lstrip("v").split(".")[0])<20:
            return done("Node.js 20 or newer is required.")
    except (OSError,ValueError,subprocess.SubprocessError):
        return done("Unable to check the Node.js version.")
    try:
        paths=(ROOT/"SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    except (OSError,ValueError):
        return done("Unable to read SHA256SUMS.txt. Extract the full ZIP.")
    inventory=[line.partition("  ")[2] for line in paths]
    suites=sorted(name.removeprefix("checks/") for name in inventory
                  if name.startswith("checks/tests/") and name.endswith(".test.cjs"))
    tasks=[
        ("integrity",CHECKS,py+["integrity.py"]),
        ("pages",CHECKS,[node,"verify16.cjs"]),
        ("guide",CHECKS,[node,"route20.cjs"]),
        ("interactions",CHECKS,[node,"logic16.test.cjs","../pages/guide.js","../pages/data.js"]),
        ("studio",CHECKS,[node,"--test",*suites])]
    for tool in ["check_greenfield","check_foundation16","check_regression17","check_regression18",
                 "check_regression19","check_regression20","check_conversion","check_pilot","card_probe","check_usage"]:
        tasks.append((tool,V,py+["tools/"+tool+".py"]))
    tasks.append(("reference",V/"reference",py+["-m","unittest","-v","test_model","test_recovery","test_join",
                                                 "test_regression17","test_regression18","test_regression19","test_regression20"]))
    for name,folder,cmd in tasks:
        row={"name":name,"cwd":folder.relative_to(ROOT).as_posix(),
             "argv":["node" if cmd[0]==node else "python3.12",*cmd[1:]]}
        report["steps"].append(row)
        try:
            result=subprocess.run(cmd,cwd=folder,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                  encoding="utf-8",errors="replace",timeout=300)
        except (OSError,subprocess.SubprocessError) as exc:
            return done(name+" could not complete. "+str(exc))
        row["exit"]=result.returncode
        row["output"]=result.stdout.strip()[-4000:]
        if result.returncode:
            if not args.json:
                print(row["output"],file=sys.stderr)
            return done(name+" returned "+str(result.returncode)+". Inspect this step before proceeding.")
        if not args.json:
            print("PASS  "+name,flush=True)
    return done()
if __name__=="__main__":
    sys.exit(main())

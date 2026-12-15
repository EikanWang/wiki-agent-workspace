"""Black-box M0 handoff test. Requires only Python 3.12 and a local socket."""
import sys, tempfile, subprocess, os, json, http.client, signal, time
from pathlib import Path
root=Path(__file__).resolve().parents[1]
env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1")
env.pop("STUDIO_DB",None)
def expect(condition,why):
    if not condition:
        raise RuntimeError(why)
def invoke(folder,*args,fail=False):
    p=subprocess.run([sys.executable,"-B",*args],cwd=folder,env=env,text=True,capture_output=True,timeout=60)
    expect((p.returncode!=0)==fail,repr(args)+p.stderr+p.stdout)
    return p.stdout+p.stderr
with tempfile.TemporaryDirectory() as d:
    folder=Path(d)
    repo=folder/"brand new"
    script=root/"bootstrap.py"
    invoke(folder,script,repo)
    before={p.relative_to(repo):p.read_bytes() for p in repo.rglob("*") if p.is_file()}
    expect("Nonempty target" in invoke(folder,script,repo,fail=True),"overwrite guard")
    expect(before=={p.relative_to(repo):p.read_bytes() for p in repo.rglob("*") if p.is_file()},"file changed")
    for target in (folder/"empty",folder/"git"):
        target.mkdir()
        if target.name=="git":
            (target/".git").mkdir()
        invoke(folder,script,target)
        expect(all((target/f).read_bytes()==b for f,b in before.items()),"different materialization")
    print("PASS | new, empty and .git-only destinations |",len(before),"files | overwrite rejected")
    def command(*args):
        return json.loads(invoke(repo,"manage.py",*args))
    info=command("doctor")
    expect(not Path(info["db"]).exists(),"doctor wrote the DB")
    expect("not initialized" in invoke(repo,"manage.py","serve","--port","0",fail=True),"implicit init")
    expect(command("migrate")=={"version":2,"applied":2},"migrate")
    meta=command("seed")
    expect(meta==command("init")==command("init")==command("status"),"unstable install")
    expect(command("migrate")["applied"]==0,"reapplied")
    print("PASS | Python",info["python"],"| SQLite",info["sqlite"],"| doctor, migration, seed, init twice, status")
    rid=command("enqueue","--key","first","--value","7")["id"]
    expect(command("read",rid)["state"]=="queued","offline enqueue")
    for i in range(2):
        p=subprocess.Popen([sys.executable,"-B","manage.py","serve","--port","0"],env=env,cwd=repo,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            origin=json.loads(p.stdout.readline())["url"]
            def request(path):
                c=http.client.HTTPConnection(origin[7:],timeout=4)
                try:
                    c.request("GET",path)
                    r=c.getresponse()
                    expect(r.status==200,path)
                    return json.loads(r.read())
                finally:
                    c.close()
            expect(request("/health")==meta,"wrong store")
            for _ in range(100):
                result=request("/api/probes/"+rid)
                if result["state"]=="completed":
                    break
                time.sleep(.05)
            expect(result["result"]==8 and result["events"]==[{"seq":1,"kind":"queued"},{"seq":2,"kind":"completed"}],"bad result")
        finally:
            if os.name=="posix":
                p.send_signal(signal.SIGINT)
            else:
                p.terminate()
            p.communicate(timeout=10)
        expect(command("read",rid)==result,"restart")
    print("PASS | offline queue, HTTP, worker, stop, restart | 7 -> 8 | same ID and two events")
    output=invoke(repo,"-m","unittest","discover","-s","tests","-v")
    expect("Ran 8 tests" in output and "OK" in output,output)
    print("PASS | 8 M0 tests |",", ".join(line.split()[0] for line in output.splitlines() if line.startswith("test_")))
    print("Scope | local diagnostics only. No browser automation, live providers or product acceptance.")


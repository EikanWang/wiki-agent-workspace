import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from . import store
from .store import ROOT, require, unique_fields
from .probe import Conflict, enqueue, get_run, loop, validate_request

STATIC={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}

class Handler(BaseHTTPRequestHandler):
    def send(self,code,obj,mime="application/json"):
        data=obj if isinstance(obj,bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self,write):
        origin=self.server.origin
        if self.headers.get_all("Host")!=[origin[7:]] or self.headers.get_all("Origin",[origin])!=[origin]:
            return self.send(403,{"error":"origin"})
        parsing=write
        try:
            if write or self.path.startswith("/api/probes/"):
                if self.headers.get_all("X-Studio-Store",[self.server.store_id])!=[self.server.store_id]:
                    return self.send(409,{"error":"store_changed"})
            if write:
                if self.path!="/api/probes":
                    return self.send(404,{"error":"unknown path"})
                lengths=self.headers.get_all("Content-Length",[])
                require(len(lengths)==1 and re.fullmatch("[0-9]+",lengths[0]) and
                        "Transfer-Encoding" not in self.headers,"invalid body length")
                n=int(lengths[0])
                require(0<n<=1024 and len(self.headers.get_all("Content-Type",[]))==1
                        and self.headers.get_content_type()=="application/json","expected small JSON")
                body=self.rfile.read(n)
                require(len(body)==n,"incomplete body")
                obj=json.loads(body.decode("utf-8"),object_pairs_hook=unique_fields)
                require(isinstance(obj,dict) and set(obj)=={"key","value"},"wrong fields")
                validate_request(obj["key"],obj["value"])
                parsing=False
                if not self.server.worker.is_alive():
                    return self.send(503,{"error":"worker stopped"})
                return self.send(202,enqueue(obj["key"],obj["value"],self.server.db_path,expected_store=self.server.store_id))
            if self.path in STATIC:
                filename,mime=STATIC[self.path]
                return self.send(200,(ROOT/"probe_web"/filename).read_bytes(),mime)
            if self.path=="/health":
                if not self.server.worker.is_alive():
                    return self.send(503,{"error":"worker stopped"})
                return self.send(200,store.status(self.server.db_path,expected_store=self.server.store_id))
            if re.fullmatch("/api/probes/[0-9a-f]{32}",self.path):
                return self.send(200,get_run(self.path.rsplit("/",1)[1],self.server.db_path,expected_store=self.server.store_id))
            return self.send(404,{"error":"unknown path"})
        except Conflict:
            self.send(409,{"error":"request_conflict"})
        except KeyError:
            self.send(404,{"error":"unknown run"})
        except (sqlite3.Error,OSError):
            self.send(503,{"error":"store unavailable"})
        except ValueError:
            self.send(400 if parsing else 503,{"error":"invalid input or store"})

    def do_GET(self):
        self.handle_api(False)
    def do_POST(self):
        self.handle_api(True)

def serve(port,path=None):
    path=path or store.default_db()
    require(0<=port<=65535,"bad port")
    info=store.status(path)
    stop=Event()
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as http:
        http.origin="http://127.0.0.1:"+str(http.server_port)
        http.store_id=info["store"]
        http.db_path=path
        http.worker=Thread(target=loop,args=(stop,http.store_id,path),daemon=True)
        http.worker.start()
        print(json.dumps({"url":http.origin,**info}),flush=True)
        try:
            http.serve_forever(poll_interval=.2)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            http.worker.join(timeout=6)

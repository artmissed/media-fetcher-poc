import os, time, json
from http.server import BaseHTTPRequestHandler, HTTPServer
START=time.time()
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body=json.dumps({"ok":True,"uptime_s":round(time.time()-START,1),"ts":time.time()}).encode()
        self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        n=int(self.headers.get("Content-Length",0)); data=self.rfile.read(n)
        print("WEBHOOK", time.time(), data[:500], flush=True)
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok":true}')
    def log_message(self,*a): pass
HTTPServer(("0.0.0.0", int(os.environ.get("PORT",8080))), H).serve_forever()

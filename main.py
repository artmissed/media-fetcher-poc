import os, time, json, threading, subprocess, urllib.request, urllib.parse, mimetypes, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
TOKEN=os.environ.get("BOT_TOKEN","")
TURSO_URL=os.environ.get("TURSO_DATABASE_URL","").replace("libsql://","https://")
TURSO_TOKEN=os.environ.get("TURSO_AUTH_TOKEN","")
MAX_BYTES=45*1024*1024
lock=threading.Lock(); cache={}
def api(method, data=None, files=None):
    url=f"https://api.telegram.org/bot{TOKEN}/{method}"
    if files:
        boundary="----"+uuid.uuid4().hex; body=b""
        for k,v in (data or {}).items():
            body+=f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
        for k,(fn,content) in files.items():
            body+=f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{fn}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode()+content+b"\r\n"
        body+=f"--{boundary}--\r\n".encode()
        req=urllib.request.Request(url,data=body,headers={"Content-Type":f"multipart/form-data; boundary={boundary}"})
    else:
        req=urllib.request.Request(url,data=urllib.parse.urlencode(data or {}).encode())
    with urllib.request.urlopen(req,timeout=120) as r: return json.loads(r.read())
def turso(sql,args=None):
    if not TURSO_URL or not TURSO_TOKEN: return None
    payload={"requests":[{"type":"execute","stmt":{"sql":sql,"args":[{"type":"text","value":str(a)} for a in (args or [])]}},{"type":"close"}]}
    req=urllib.request.Request(TURSO_URL+"/v2/pipeline",data=json.dumps(payload).encode(),
        headers={"Authorization":f"Bearer {TURSO_TOKEN}","Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=30) as r: return json.loads(r.read())
def job(chat_id,url,mp3=False):
    with lock:
        try:
            key=url+("|mp3" if mp3 else "")
            if key in cache:
                api("sendDocument",{"chat_id":chat_id,"document":cache[key]}); return
            api("sendMessage",{"chat_id":chat_id,"text":"Fetching… (authorized sources only, max 45 MB)"})
            turso("INSERT INTO jobs(chat_id,url,status,created) VALUES(?,?,?,?)",[chat_id,url,"running",int(time.time())])
            out=f"/tmp/{uuid.uuid4().hex}.%(ext)s"
            ff=""
            try:
                import imageio_ffmpeg; ff=imageio_ffmpeg.get_ffmpeg_exe()
            except Exception: pass
            fmt=["-x","--audio-format","mp3","--audio-quality","192K"] if mp3 else ["-f","bv*[height<=720]+ba/b[height<=720]/b","--merge-output-format","mp4"]
            cmd=["yt-dlp"]+(["--ffmpeg-location",ff] if ff else [])+["--no-playlist","--js-runtimes","deno","--extractor-args","youtube:player_client=default,android","--max-filesize","45M"]+fmt+["-o",out,url]
            p=subprocess.run(cmd,capture_output=True,text=True,timeout=600)
            files=[f for f in os.listdir("/tmp") if f.startswith(out.split("/")[-1].split(".")[0])]
            if p.returncode!=0 or not files: raise RuntimeError((p.stderr or "download failed")[-300:])
            path="/tmp/"+files[0]
            if os.path.getsize(path)>MAX_BYTES: raise RuntimeError("file over 45 MB limit")
            with open(path,"rb") as f: content=f.read()
            res=api("sendDocument",{"chat_id":chat_id},{"document":(files[0],content)})
            fid=res.get("result",{}).get("document",{}).get("file_id")
            if fid:
                cache[key]=fid
                turso("INSERT OR REPLACE INTO cache(url,file_id) VALUES(?,?)",[key,fid])
            os.remove(path)
            turso("UPDATE jobs SET status='done' WHERE url=?",[url])
        except Exception as e:
            try: api("sendMessage",{"chat_id":chat_id,"text":f"Couldn't fetch that: {e}"})
            except Exception: pass
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        b=json.dumps({"ok":True,"bot":"ArmandDownloadBot","ts":time.time()}).encode()
        self.send_response(200);self.send_header("Content-Type","application/json");self.end_headers();self.wfile.write(b)
    def do_POST(self):
        n=int(self.headers.get("Content-Length",0)); upd=json.loads(self.rfile.read(n) or b"{}")
        self.send_response(200);self.end_headers();self.wfile.write(b'{"ok":true}')
        msg=upd.get("message") or {}; text=(msg.get("text") or "").strip(); chat=(msg.get("chat") or {}).get("id")
        if not chat or not text: return
        if text.startswith("/start"):
            threading.Thread(target=lambda:api("sendMessage",{"chat_id":chat,"text":"Armand Downloader 🎬\nSend me a link to media you own or that's public-domain / Creative Commons / explicitly authorized, and I'll fetch it (max 45 MB). Add mp3 after a link for audio-only MP3."}),daemon=True).start()
        elif text.startswith("http") or text.lower().startswith("/mp3"):
            mp3=text.lower().startswith("/mp3") or " mp3" in text.lower()
            url=[w for w in text.split() if w.startswith("http")][0]
            threading.Thread(target=job,args=(chat,url,mp3),daemon=True).start()
        else:
            threading.Thread(target=lambda:api("sendMessage",{"chat_id":chat,"text":"Send a media link and I'll fetch it."}),daemon=True).start()
    def log_message(self,*a): pass
if __name__=="__main__":
    try:
        turso("CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,chat_id TEXT,url TEXT,status TEXT,created INTEGER)")
        turso("CREATE TABLE IF NOT EXISTS cache(url TEXT PRIMARY KEY,file_id TEXT)")
    except Exception as e: print("turso init",e,flush=True)
    ThreadingHTTPServer(("0.0.0.0",int(os.environ.get("PORT",8080))),H).serve_forever()

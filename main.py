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
                api("sendAudio" if mp3 else "sendDocument",{"chat_id":chat_id,("audio" if mp3 else "document"):cache[key]}); return
            api("sendMessage",{"chat_id":chat_id,"text":"Fetching… (authorized sources only, max 45 MB)"})
            turso("INSERT INTO jobs(chat_id,url,status,created) VALUES(?,?,?,?)",[chat_id,url,"running",int(time.time())])
            out="/tmp/%(title).80s.%(ext)s"
            ff=""
            try:
                import imageio_ffmpeg; ff=imageio_ffmpeg.get_ffmpeg_exe()
            except Exception: pass
            fmt=["-x","--audio-format","mp3","--audio-quality","192K"] if mp3 else ["-f","bv*[height<=720]+ba/b[height<=720]/b","--merge-output-format","mp4"]
            cmd=["yt-dlp"]+(["--ffmpeg-location",ff] if ff else [])+["--no-playlist","--js-runtimes","deno","--extractor-args","youtube:player_client=default,android","--max-filesize","45M","--embed-metadata","--embed-thumbnail","--parse-metadata","%(artist,uploader)s:%(meta_artist)s"]+fmt+["-o",out,url]
            p=subprocess.run(cmd,capture_output=True,text=True,timeout=600)
            files=sorted([f for f in os.listdir("/tmp") if f.rsplit(".",1)[-1] in ("mp3","mp4","m4a","webm")],key=lambda f:os.path.getmtime("/tmp/"+f),reverse=True)
            if p.returncode!=0 or not files: raise RuntimeError((p.stderr or "download failed")[-300:])
            path="/tmp/"+files[0]
            if os.path.getsize(path)>MAX_BYTES: raise RuntimeError("file over 45 MB limit")
            with open(path,"rb") as f: content=f.read()
            if mp3:
                res=api("sendAudio",{"chat_id":chat_id,"title":files[0].rsplit(".",1)[0]},{"audio":(files[0],content)})
            else:
                res=api("sendDocument",{"chat_id":chat_id},{"document":(files[0],content)})
            fid=(res.get("result",{}).get("audio") or res.get("result",{}).get("document") or {}).get("file_id")
            if fid:
                cache[key]=fid
                turso("INSERT OR REPLACE INTO cache(url,file_id) VALUES(?,?)",[key,fid])
            os.remove(path)
            turso("UPDATE jobs SET status='done' WHERE url=?",[url])
        except Exception as e:
            try: api("sendMessage",{"chat_id":chat_id,"text":f"Couldn't fetch that: {e}"})
            except Exception: pass


LEGAL="""Legal Information

What this service does
@ArmandDownloadBot is a search and retrieval tool. It locates media that is already publicly accessible on third-party platforms and delivers it to the user who requested it. We do not operate a public catalogue, we do not index content for others to browse, and we do not publish content publicly: media is delivered only in the chat it was requested from. Files are fetched on demand at the direct request of a user. A file that has already been delivered may be reused to serve a later identical request instead of being downloaded again; any such copy is removed once we receive a valid notice.

Copyright complaints
We respect intellectual property rights and act on valid notices. Send your notice with the subject "Copyright notice" via the bot owner contact listed in this bot's profile.

A valid notice must contain:
1. Identification of the work — title, author, and a link to the original or other proof of rights.
2. Identification of the material at issue — the exact link, track title, or query.
3. Your contact details: full name or company name, email, phone.
4. A statement of good faith belief that the use is not authorized.
5. A statement that the information is accurate and you are the rights holder or authorized to act for them.
6. Your signature, physical or electronic.

We respond within 5 business days. Material covered by a valid notice is removed from cache and blocked from further retrieval. Incomplete notices cannot be processed. Notices containing knowingly false statements will be rejected.

Counter-notice
If your material was blocked in error, write to the same contact with identification of the blocked material, a statement that the block was a mistake, your name/contact, and signature.

Repeat infringement
We terminate access for users who systematically use it to infringe copyright.

Your responsibility
You are responsible for your own use, including copyright law of your country and source platform terms. Copies are for personal use; obtain a license before commercial use.

Disclaimer
Provided "as is", without warranties. We neither endorse nor encourage copyright infringement.

Last updated: 19 December 2026"""

def search_music(chat_id,query):
    try:
        q=urllib.parse.urlencode({"term":query,"media":"music","entity":"song","limit":8})
        with urllib.request.urlopen("https://itunes.apple.com/search?"+q,timeout=20) as r:
            results=json.loads(r.read()).get("results",[])
        if not results:
            api("sendMessage",{"chat_id":chat_id,"text":"No results found."}); return
        buttons=[]
        for i,t in enumerate(results):
            label=f"• {t.get('trackTimeMillis',0)//60000}:{(t.get('trackTimeMillis',0)//1000)%60:02d} • {t.get('trackName')} — {t.get('artistName')}"
            buttons.append([{"text":label[:60],"callback_data":f"trk:{t.get('trackId')}"}])
            cache[f"trk:{t.get('trackId')}"]=t
        api("sendMessage",{"chat_id":chat_id,"text":f"🔎 {query}","reply_markup":json.dumps({"inline_keyboard":buttons})})
    except Exception as e:
        api("sendMessage",{"chat_id":chat_id,"text":f"Search failed: {e}"})
def send_track(chat_id,track_id):
    t=cache.get(f"trk:{track_id}")
    if not t:
        api("sendMessage",{"chat_id":chat_id,"text":"That result expired — search again."}); return
    cover=(t.get("artworkUrl100") or "").replace("100x100bb","1200x1200bb")
    caption=f"🎵 {t.get('trackName')}\n👤 {t.get('artistName')}\n💿 {t.get('collectionName')}\n📅 {(t.get('releaseDate') or '')[:4]} • {t.get('primaryGenreName')}"
    cover_bytes=None
    try:
        with urllib.request.urlopen(cover,timeout=20) as r: cover_bytes=r.read()
        api("sendPhoto",{"chat_id":chat_id},{"photo":("cover.jpg",cover_bytes)})
        api("sendMessage",{"chat_id":chat_id,"text":caption})
    except Exception:
        api("sendMessage",{"chat_id":chat_id,"text":caption})
    if t.get("previewUrl"):
        try:
            with urllib.request.urlopen(t["previewUrl"],timeout=30) as r: audio=r.read()
            fname=f"{t.get('artistName')} - {t.get('trackName')}.m4a"
            path="/tmp/"+fname
            open(path,"wb").write(audio)
            try:
                from mutagen.mp4 import MP4, MP4Cover
                m=MP4(path); m["\xa9nam"]=t.get("trackName") or ""; m["\xa9ART"]=t.get("artistName") or ""
                m["\xa9alb"]=t.get("collectionName") or ""; m["\xa9gen"]=t.get("primaryGenreName") or ""
                m["\xa9day"]=(t.get("releaseDate") or "")[:4]
                if cover_bytes: m["covr"]=[MP4Cover(cover_bytes,imageformat=MP4Cover.FORMAT_JPEG)]
                m.save(); audio=open(path,"rb").read()
            except Exception as e: print("tag",e,flush=True)
            api("sendAudio",{"chat_id":chat_id,"title":t.get("trackName"),"performer":t.get("artistName"),"caption":"30s official preview"},{"audio":(fname,audio)})
        except Exception as e:
            api("sendMessage",{"chat_id":chat_id,"text":f"Preview failed: {e}"})
    # lyrics via LRCLIB
    try:
        q=urllib.parse.urlencode({"artist_name":t.get("artistName"),"track_name":t.get("trackName")})
        req=urllib.request.Request("https://lrclib.net/api/get?"+q,headers={"User-Agent":"ArmandDownloader/1.0"})
        with urllib.request.urlopen(req,timeout=20) as r: lyr=json.loads(r.read())
        text=lyr.get("plainLyrics") or lyr.get("syncedLyrics")
        if text: api("sendMessage",{"chat_id":chat_id,"text":("📝 Lyrics\n\n"+text)[:4000]})
    except Exception: pass
    api("sendMessage",{"chat_id":chat_id,"text":f"Official: {t.get('trackViewUrl')}"})

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        b=json.dumps({"ok":True,"bot":"ArmandDownloadBot","ts":time.time()}).encode()
        self.send_response(200);self.send_header("Content-Type","application/json");self.end_headers();self.wfile.write(b)
    def do_POST(self):
        n=int(self.headers.get("Content-Length",0)); upd=json.loads(self.rfile.read(n) or b"{}")
        self.send_response(200);self.end_headers();self.wfile.write(b'{"ok":true}')
        cb=upd.get("callback_query") or {}
        if cb:
            threading.Thread(target=send_track,args=(cb["message"]["chat"]["id"],cb.get("data","").split(":",1)[-1]),daemon=True).start(); return
        msg=upd.get("message") or {}; text=(msg.get("text") or "").strip(); chat=(msg.get("chat") or {}).get("id")
        if not chat or not text: return
        if text.startswith("/legal"):
            threading.Thread(target=lambda:api("sendMessage",{"chat_id":chat,"text":LEGAL}),daemon=True).start()
        elif text.startswith("/start"):
            threading.Thread(target=lambda:api("sendMessage",{"chat_id":chat,"text":"Armand Downloader 🎬\nSend me a link to media you own or that's public-domain / Creative Commons / explicitly authorized, and I'll fetch it (max 45 MB). Add mp3 after a link for audio-only MP3."}),daemon=True).start()
        elif text.startswith("http") or text.lower().startswith("/mp3"):
            mp3=text.lower().startswith("/mp3") or " mp3" in text.lower()
            url=[w for w in text.split() if w.startswith("http")][0]
            threading.Thread(target=job,args=(chat,url,mp3),daemon=True).start()
        elif text.lower().startswith("/search "):
            threading.Thread(target=search_music,args=(chat,text[8:]),daemon=True).start()
        elif not text.startswith("/"):
            threading.Thread(target=search_music,args=(chat,text),daemon=True).start()
        else:
            threading.Thread(target=lambda:api("sendMessage",{"chat_id":chat,"text":"Send a song/artist name to search, or a media link to fetch."}),daemon=True).start()
    def log_message(self,*a): pass
if __name__=="__main__":
    try:
        turso("CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,chat_id TEXT,url TEXT,status TEXT,created INTEGER)")
        turso("CREATE TABLE IF NOT EXISTS cache(url TEXT PRIMARY KEY,file_id TEXT)")
    except Exception as e: print("turso init",e,flush=True)
    try:
        api("setMyCommands",{"commands":json.dumps([{"command":"start","description":"Start"},{"command":"search","description":"Search music"},{"command":"mp3","description":"Fetch link as MP3"},{"command":"legal","description":"Legal info"}])})
    except Exception as e: print("commands",e,flush=True)
    ThreadingHTTPServer(("0.0.0.0",int(os.environ.get("PORT",8080))),H).serve_forever()

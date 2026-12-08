import world76
import os, sqlite3, hashlib, secrets, json, time, re, hmac
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
DB=Path(os.environ.get('AC_DB',str(ROOT/'accounts.sqlite3')))
DB.parent.mkdir(parents=True,exist_ok=True)
TTL=7*86400

def db():
    c=sqlite3.connect(DB, timeout=15); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c

def hashed(p,s): return hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(s),310000).hex()
def valid_id(s): return isinstance(s,str) and bool(re.fullmatch(r'[a-z0-9_]{3,24}',s))
def valid_name(s): return isinstance(s,str) and 1<=len(s.strip())<=20 and not any(ord(x)<32 for x in s)
def valid_pw(s): return isinstance(s,str) and 8<=len(s)<=128

def init():
    with db() as c:
        c.executescript('''PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, salt TEXT NOT NULL, pw TEXT NOT NULL, admin INTEGER DEFAULT 0, settings TEXT DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, uid TEXT REFERENCES users(id), expires INTEGER);
        CREATE TABLE IF NOT EXISTS friends(a TEXT REFERENCES users(id), b TEXT REFERENCES users(id), sender TEXT, accepted INTEGER DEFAULT 0, PRIMARY KEY(a,b));
        CREATE TABLE IF NOT EXISTS invites(id TEXT PRIMARY KEY, sender TEXT REFERENCES users(id), recipient TEXT REFERENCES users(id), code TEXT, rule TEXT, created INTEGER);
        CREATE TABLE IF NOT EXISTS matches(uid TEXT REFERENCES users(id), id TEXT, outcome TEXT, mode TEXT, rule TEXT, level TEXT, created INTEGER, PRIMARY KEY(uid,id));''')
        if 'channel' not in {r['name'] for r in c.execute('PRAGMA table_info(invites)')} :
            c.execute('ALTER TABLE invites ADD COLUMN channel INTEGER NOT NULL DEFAULT 1 CHECK(channel IN (1,2))')
        aid=os.environ.get('AC_ADMIN_ID','').lower(); pw=os.environ.get('AC_ADMIN_PASSWORD','')
        if aid or pw:
            if not valid_id(aid) or not valid_pw(pw): raise ValueError('AC_ADMIN_ID / AC_ADMIN_PASSWORD invalid')
            row=c.execute('SELECT * FROM users WHERE id=?',(aid,)).fetchone()
            if row and not hmac.compare_digest(row['pw'],hashed(pw,row['salt'])): raise ValueError('Admin ID already exists with a different password')
            if not row:
                salt=secrets.token_hex(16); c.execute('INSERT INTO users(id,name,salt,pw,admin) VALUES(?,?,?,?,1)',(aid,'관리자',salt,hashed(pw,salt)))
            else: c.execute('UPDATE users SET admin=1 WHERE id=?',(aid,))

def stats(c,uid):
    rows=c.execute('SELECT outcome FROM matches WHERE uid=? ORDER BY created,rowid',(uid,)).fetchall(); w=l=d=st=best=0
    for r in rows:
        o=r['outcome']; w+=o=='win'; l+=o=='loss'; d+=o=='draw'; st=st+1 if o=='win' else 0; best=max(st,best)
    return dict(games=len(rows),wins=w,losses=l,draws=d,streak=st,best=best)
def profile(c,uid):
    r=c.execute('SELECT id,name,admin,settings FROM users WHERE id=?',(uid,)).fetchone(); return dict(id=r['id'],name=r['name'],admin=bool(r['admin']),settings=json.loads(r['settings']),stats=stats(c,uid))
class APIError(Exception):
    def __init__(self,msg,status=400): self.msg=msg; self.status=status
class Handler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args): print('%s - %s'%(self.client_address[0],fmt%args),flush=True)
    def respond(self,data,status=200,cookie=None):
        body=json.dumps(data,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Length',str(len(body)))
        if cookie: self.send_header('Set-Cookie',cookie)
        self.end_headers(); self.wfile.write(body)
    def session_cookie(self,token,age):
        secure='; Secure' if os.environ.get('AC_SECURE_COOKIE')=='1' else ''
        return f'ac_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}'+secure
    def token(self):
        try:
            c=SimpleCookie(self.headers.get('Cookie','')); return c['ac_session'].value if 'ac_session' in c else ''
        except Exception: return ''
    def uid(self,c):
        t=hashlib.sha256(self.token().encode()).hexdigest(); row=c.execute('SELECT uid FROM sessions WHERE token=? AND expires>?',(t,int(time.time()))).fetchone(); return row['uid'] if row else None
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/admin.html': return self.respond({'error':'공개 서버에서는 관리자 페이지를 제공하지 않습니다.'},404)
        if path in ('/','/index.html','/download/game.html'):
            p=ROOT/'index.html'; self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8');
            if path=='/download/game.html': self.send_header('Content-Disposition','attachment; filename=augment_chess_v79.html')
            self.send_header('Content-Length',str(p.stat().st_size)); self.send_header('Cache-Control','no-cache'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers()
            try:
                with p.open('rb') as f:
                    while chunk:=f.read(65536): self.wfile.write(chunk)
            except (BrokenPipeError,ConnectionResetError): pass
        elif path=='/api/health': self.respond({'ok':True,'download79':True})
        else: self.respond({'error':'찾을 수 없습니다.'},404)
    def do_POST(self):
        try:
            if self.headers.get('X-Augment-Client')!='74': raise APIError('잘못된 요청',403)
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=(524288 if urlsplit(self.path).path=='/api/world' else 16384): raise APIError('잘못된 요청 크기')
            data=json.loads(self.rfile.read(size));
            if not isinstance(data,dict): raise APIError('잘못된 요청')
            path=urlsplit(self.path).path; cookie=None
            with db() as c:
                c.execute('BEGIN IMMEDIATE'); uid=self.uid(c); now=int(time.time())
                if path in ('/api/register','/api/login'):
                    aid=data.get('id',''); aid=aid.strip().lower() if isinstance(aid,str) else ''; pw=data.get('password')
                    if not valid_id(aid) or not valid_pw(pw): raise APIError('아이디 3~24자(영문·숫자·_), 비밀번호 8~128자')
                    row=c.execute('SELECT * FROM users WHERE id=?',(aid,)).fetchone()
                    if path.endswith('register'):
                        if row: raise APIError('이미 사용 중인 아이디입니다.',409)
                        name=data.get('name','');
                        if not valid_name(name): raise APIError('닉네임은 1~20자입니다.')
                        salt=secrets.token_hex(16); c.execute('INSERT INTO users(id,name,salt,pw) VALUES(?,?,?,?)',(aid,name.strip(),salt,hashed(pw,salt)))
                    elif not row or not hmac.compare_digest(row['pw'],hashed(pw,row['salt'])): raise APIError('아이디 또는 비밀번호가 올바르지 않습니다.',401)
                    c.execute('DELETE FROM sessions WHERE expires<=? OR token=?',(now,hashlib.sha256(self.token().encode()).hexdigest()))
                    token=secrets.token_urlsafe(32); c.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),aid,now+TTL)); cookie=self.session_cookie(token,TTL); out=profile(c,aid)
                elif path=='/api/logout':
                    c.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(self.token().encode()).hexdigest(),)); cookie=self.session_cookie('',0); out={'ok':True}
                else:
                    if not uid: raise APIError('로그인이 필요합니다.',401)
                    if path=='/api/world': out=world76.handle(c,uid,data,APIError)
                    elif path=='/api/me': out=profile(c,uid)
                    elif path=='/api/profile':
                        name=data.get('name'); settings=data.get('settings',{})
                        if not valid_name(name) or not isinstance(settings,dict): raise APIError('닉네임 또는 설정을 확인하세요.')
                        clean={k:bool(settings.get(k,False)) for k in ('muted','reduced','flip','view3d')}; c.execute('UPDATE users SET name=?,settings=? WHERE id=?',(name.strip(),json.dumps(clean),uid)); out=profile(c,uid)
                    elif path=='/api/social':
                        rows=c.execute('SELECT f.*, u.id AS uid,u.name FROM friends f JOIN users u ON u.id=CASE WHEN f.a=? THEN f.b ELSE f.a END WHERE f.a=? OR f.b=? ORDER BY u.name',(uid,uid,uid)).fetchall(); c.execute('DELETE FROM invites WHERE created<?',(now-600,)); inv=c.execute('SELECT i.*,u.name FROM invites i JOIN users u ON u.id=i.sender WHERE recipient=? ORDER BY created DESC',(uid,)).fetchall(); out={'friends':[dict(id=r['uid'],name=r['name'],status='friend' if r['accepted'] else 'sent' if r['sender']==uid else 'received') for r in rows],'invites':[dict(id=r['id'],sender=r['sender'],name=r['name'],code=r['code'],rule=r['rule'],channel=r['channel']) for r in inv]}
                    elif path.startswith('/api/friend/'):
                        other=data.get('id');
                        if not valid_id(other) or other==uid or not c.execute('SELECT 1 FROM users WHERE id=?',(other,)).fetchone(): raise APIError('해당 친구 아이디를 찾을 수 없습니다.')
                        a,b=sorted([uid,other]); row=c.execute('SELECT * FROM friends WHERE a=? AND b=?',(a,b)).fetchone(); action=path.rsplit('/',1)[1]
                        if action=='add':
                            if row: raise APIError('이미 친구 또는 요청 대기 상태입니다.',409)
                            c.execute('INSERT INTO friends VALUES(?,?,?,0)',(a,b,uid))
                        elif action=='accept':
                            if not row or row['accepted'] or row['sender']==uid: raise APIError('수락할 요청이 없습니다.')
                            c.execute('UPDATE friends SET accepted=1 WHERE a=? AND b=?',(a,b))
                        elif action=='remove':
                            c.execute('DELETE FROM friends WHERE a=? AND b=?',(a,b)); c.execute('DELETE FROM invites WHERE (sender=? AND recipient=?) OR (sender=? AND recipient=?)',(uid,other,other,uid))
                        else: raise APIError('잘못된 요청',404)
                        out={'ok':True}
                    elif path=='/api/invite':
                        other=data.get('id'); code=data.get('code'); rule=data.get('rule'); channel=data.get('channel',1)
                        if type(channel) is not int or channel not in (1,2): raise APIError('1서버 또는 2서버를 선택하세요.')
                        if not valid_id(other) or not isinstance(code,str) or not re.fullmatch('[A-HJ-NP-Z2-9]{8}',code) or rule not in ('classic','augment','chaos'): raise APIError('초대 정보가 잘못되었습니다.')
                        a,b=sorted([uid,other]);
                        if not c.execute('SELECT 1 FROM friends WHERE a=? AND b=? AND accepted=1',(a,b)).fetchone(): raise APIError('친구만 초대할 수 있습니다.')
                        c.execute('DELETE FROM invites WHERE sender=? AND recipient=?',(uid,other)); c.execute('INSERT INTO invites(id,sender,recipient,code,rule,created,channel) VALUES(?,?,?,?,?,?,?)',(secrets.token_hex(16),uid,other,code,rule,now,channel)); out={'ok':True}
                    elif path=='/api/invite/remove':
                        c.execute('DELETE FROM invites WHERE id=? AND recipient=?',(str(data.get('id','')),uid)); out={'ok':True}
                    elif path=='/api/match':
                        mid=data.get('id'); outcome=data.get('outcome'); mode=data.get('mode'); rule=data.get('rule'); level=data.get('level','')
                        if not isinstance(mid,str) or not re.fullmatch('[a-f0-9-]{32,40}',mid) or outcome not in ('win','loss','draw') or mode not in ('ai','online') or rule not in ('classic','augment','chaos') or level not in ('','easy','normal','hard','extreme','hardcore'): raise APIError('잘못된 전적 정보')
                        c.execute('INSERT OR IGNORE INTO matches VALUES(?,?,?,?,?,?,?)',(uid,mid,outcome,mode,rule,level,now)); out=profile(c,uid)
                    else: raise APIError('찾을 수 없습니다.',404)
            self.respond(out,cookie=cookie)
        except APIError as e: self.respond({'error':e.msg},e.status)
        except (ValueError,TypeError,KeyError,json.JSONDecodeError): self.respond({'error':'요청 형식을 확인하세요.'},400)
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception as e: print(type(e).__name__,str(e),flush=True); self.respond({'error':'서버 오류입니다. 잠시 후 다시 시도하세요.'},500)
if __name__=='__main__':
    init(); host=os.environ.get('AC_HOST','127.0.0.1'); port=int(os.environ.get('PORT',os.environ.get('AC_PORT','8000'))); print(f'Augment Chess: http://{host}:{port}',flush=True); ThreadingHTTPServer((host,port),Handler).serve_forever()

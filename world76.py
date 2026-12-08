"""Two channel room directory and authenticated HTTP relay. Ephemeral rooms/chat."""
import time, secrets, re, json
from collections import deque
ROOMS={}; CHAT={1:deque(maxlen=100),2:deque(maxlen=100)}; LAST={}; COUNTER=0
# Called under server.py's BEGIN IMMEDIATE transaction (serialized within this process).
def handle(c,uid,d,err):
    global COUNTER
    now=time.monotonic(); a=d.get('action'); ch=d.get('channel')
    if type(ch) is not int or ch not in (1,2): raise err('서버를 선택하세요.')
    name=c.execute('SELECT name FROM users WHERE id=?',(uid,)).fetchone()[0]
    for k,r in list(ROOMS.items()):
        if now-r['seen'].get(r['host'],0)>90 or (r['guest'] and now-r['seen'].get(r['guest'],0)>90): del ROOMS[k]
    for k,t in list(LAST.items()):
        if now-t>120: del LAST[k]
    def view(r):
        return {k:r[k] for k in ('code','title','rule','bans','public','spectate','hostName','guestName','status')}
    def member(r): return uid in (r['host'],r['guest'])
    if a=='list':
        return {'rooms':[view(r) for (n,k),r in ROOMS.items() if n==ch and (r['public'] or member(r))], 'chat':list(CHAT[ch])}
    if a=='chat':
        text=d.get('text'); key=(uid,ch)
        if not isinstance(text,str) or not 1<=len(text.strip())<=240 or any(ord(x)<32 for x in text): raise err('채팅은 1~240자로 입력하세요.')
        if now-LAST.get(key,-1000)<1: raise err('채팅은 1초 간격으로 보낼 수 있습니다.',429)
        LAST[key]=now; COUNTER+=1; CHAT[ch].append({'id':COUNTER,'name':name,'text':text.strip(),'time':int(time.time())}); return {'ok':True}
    if a=='create':
        title=d.get('title'); rule=d.get('rule'); bans=d.get('bans',[])
        if not isinstance(title,str) or not 1<=len(title.strip())<=40 or any(ord(x)<32 for x in title) or rule not in ('classic','augment','chaos') or not isinstance(bans,list) or any(type(x) is not int or x not in range(7) for x in bans): raise err('방 설정을 확인하세요.')
        if len(ROOMS)>=200: raise err('방이 가득 찼습니다.',503)
        if any(member(r) for r in ROOMS.values()): raise err('기존 방을 나간 뒤 생성하세요.',409)
        code=''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(8))
        while (ch,code) in ROOMS: code=''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(8))
        r=dict(code=code,title=title.strip(),rule=rule,bans=sorted(set(bans)),public=d.get('public') is True,spectate=d.get('spectate') is True,host=uid,hostName=name,guest=None,guestName=None,status='waiting',seen={uid:now},messages={uid:deque(maxlen=256)},serial=0,board=None,watchers={})
        ROOMS[ch,code]=r;return view(r)
    code=d.get('code'); r=ROOMS.get((ch,code)) if isinstance(code,str) else None
    if not r: raise err('방이 종료되었거나 존재하지 않습니다.',404)
    if a=='join':
        if member(r): raise err('이미 방에 참가했습니다.',409)
        if any(member(v) for v in ROOMS.values()): raise err('기존 방을 나간 뒤 참가하세요.',409)
        if r['guest'] or r['status']!='waiting': raise err('이미 참가자가 있거나 대전이 진행 중입니다.',409)
        r['guest']=uid;r['guestName']=name;r['seen'][uid]=now;r['messages'][uid]=deque(maxlen=256);return view(r)
    if a=='watch':
        if not r['public'] or not r['spectate'] or r['status'] not in ('playing','finished') or not r['board']: raise err('현재 관전할 수 없는 방입니다.',403)
        r['watchers']={k:t for k,t in r['watchers'].items() if now-t<15};r['watchers'][uid]=now
        return {'room':view(r),'board':r['board'],'count':len(r['watchers'])}
    if not member(r): raise err('방 참가자만 사용할 수 있습니다.',403)
    r['seen'][uid]=now
    if a=='leave': del ROOMS[ch,code];return {'ok':True}
    if a=='poll':
        cursor=d.get('cursor',0)
        if type(cursor) is not int or cursor<0: raise err('잘못된 요청')
        q=r['messages'][uid]
        if q and cursor<q[0]['id']-1 and len(q)==256: raise err('동기화 범위를 초과했습니다. 다시 연결하세요.',409)
        return {'room':view(r),'messages':[m for m in q if m['id']>cursor]}
    if a=='send':
        m=d.get('message'); other=r['guest'] if uid==r['host'] else r['host']
        if not other: raise err('상대가 아직 없습니다.',409)
        if not isinstance(m,dict) or m.get('type') not in ('ready24','state','request','answer','hello','move','augment','reroll25','resign31','craft58'): raise err('지원하지 않는 메시지')
        if m['type']=='state':
            if uid!=r['host']: raise err('방장만 상태를 보낼 수 있습니다.',403)
            x=m.get('data',{});s=x.get('state',{}); b=s.get('b'); rule=r['rule']; size={'classic':128,'augment':160,'chaos':192}[rule]
            if x.get('v')!=3 or not isinstance(b,list) or len(b)!=size or any(not isinstance(p,str) or p not in '.pnbrqkPNBRQK' or len(p)!=1 for p in b) or s.get('t') not in (1,-1): raise err('잘못된 대전 상태')
            if s.get('rule54')!=rule: raise err('방 규칙이 일치하지 않습니다.')
            aug=s.get('aug',{}); tier=d.get('unused') # host engine enforces tiers; server checks awarded IDs below
            if not isinstance(aug,dict): raise err('잘못된 증강 정보')
            # Current V73/V75 card definitions, including revised tier swaps.
            grades={0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0, 6: 1, 7: 1, 8: 1, 9: 1, 10: 1, 11: 1, 12: 2, 13: 3, 14: 2, 15: 2, 16: 2, 17: 2, 18: 2, 19: 4, 20: 3, 21: 3, 22: 3, 23: 3, 24: 4, 25: 3, 26: 4, 27: 4, 28: 3, 29: 4, 30: 5, 31: 5, 32: 4, 33: 4, 34: 4, 35: 2, 36: 6, 37: 1, 38: 0, 39: 2, 40: 5, 41: 3, 42: 4, 43: 1, 44: 0, 45: 2, 46: 5}
            for ids in aug.values():
                if not isinstance(ids,list) or any(type(i) is not int or i not in grades or grades[i] in r['bans'] for i in ids): raise err('금지된 증강이 포함되어 있습니다.',403)
            result=x.get('hostResult',{}); done=result.get('done') is True; text=str(result.get('text',''))[:100]
            # Spectators get only board glyphs, public turn/status, never hidden cards or offers.
            r['board']={'b':b,'t':s['t'],'ply':s.get('ply',0),'text':text,'done':done,'seq':x.get('seq',0)};r['status']='finished' if done else 'playing'
        elif m['type'] in ('move','augment','reroll25','resign31','craft58','hello','answer') and uid==r['host'] and m['type'] not in ('answer',): raise err('잘못된 역할의 메시지',403)
        r['serial']+=1;r['messages'][other].append({'id':r['serial'],'message':m});return {'ok':True}
    raise err('지원하지 않는 요청',404)

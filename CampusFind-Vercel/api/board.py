"""CampusFind shared reports and item photos."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from PIL import Image
import io,base64,re
import os,time,secrets,hashlib,json,math,shutil
import psycopg
from urllib.parse import parse_qs,urlsplit
def connect():
 c=psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=8,prepare_threshold=None)
 try:
  if not c.execute("SELECT to_regclass('public.campusfind_photos')").fetchone()[0]:
   c.execute("SELECT pg_advisory_xact_lock(14827563)")
   c.execute('CREATE TABLE IF NOT EXISTS campusfind_reports(id TEXT PRIMARY KEY, stamp BIGINT, owner TEXT, data TEXT)')
   c.execute('CREATE TABLE IF NOT EXISTS campusfind_photos(id TEXT PRIMARY KEY, version TEXT, jpeg BYTEA)')
   c.commit()
  return c
 except Exception:
  c.close()
  raise
def action(path):
 return parse_qs(urlsplit(path).query).get('action',[''])[0]
def photo_data(value):
 if not value:return None
 if not isinstance(value,str) or not value.startswith('data:image/jpeg;base64,'):raise ValueError
 raw=base64.b64decode(value.split(',',1)[1],validate=True)
 with Image.open(io.BytesIO(raw),formats=['JPEG']) as im:
  if max(im.size)>1200:raise ValueError
  buf=io.BytesIO()
  im.convert('RGB').save(buf,'JPEG',quality=87)
  return buf.getvalue()
def store(c,i,img):
 if img:c.execute('INSERT INTO campusfind_photos VALUES(%s,%s,%s) ON CONFLICT(id) DO UPDATE SET version=excluded.version,jpeg=excluded.jpeg',(i,secrets.token_hex(6),img))
 else:c.execute('DELETE FROM campusfind_photos WHERE id=%s',(i,))
def digest(token):
 return hashlib.sha256(token.encode()).hexdigest()
def validate(d):
 if not (isinstance(d,dict) and d['kind'] in ('Lost','Found') and d['place'] in ('Courtyard','Side','Classroom','Library')):raise ValueError
 if not (set(d)=={'kind','place','room','item','detail','handoff','spot','point','view'}):raise ValueError
 for key,n in [('room',24),('item',72),('detail',400),('handoff',155),('spot',72)]:
  if not (type(d[key]) is str and len(d[key])<=n):raise ValueError
  if key in ('item','handoff') or (key=='room' and d['place']=='Classroom'):
   if not (d[key].strip()):raise ValueError
 for k,n in [('point',3),('view',5)]:
  if not (type(d[k]) is list and len(d[k])==n):raise ValueError
  for v in d[k]:
   if not (type(v) in (int,float) and abs(v)<1000 and math.isfinite(v)):raise ValueError
class handler(BaseHTTPRequestHandler):
 def reply(self,data,status=200):
  body=json.dumps(data).encode()
  self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store')
  self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_GET(self):
  if not os.getenv('DATABASE_URL'):return self.reply({},503)
  path='/'+action(self.path)
  if re.fullmatch(r'/photo/[a-f0-9]{24}/[a-f0-9]{12}',path):
   with connect() as c:
    row=c.execute('SELECT jpeg FROM campusfind_photos WHERE id=%s AND version=%s',path.split('/')[-2:]).fetchone()
    if not row:return self.reply({},404)
    self.send_response(200);self.send_header('Content-Type','image/jpeg');self.send_header('X-Content-Type-Options','nosniff')
    self.send_header('Cache-Control','private, no-cache');self.send_header('Content-Length',str(len(row[0])))
    self.end_headers();self.wfile.write(row[0])
  elif path=='/reports':
   with connect() as c:
    self.reply([dict(json.loads(raw),id=i,stamp=t,photo=f'/api/board?action=photo/{i}/{v}' if v else '') for i,t,raw,v in c.execute('SELECT id,stamp,data,version FROM campusfind_reports LEFT JOIN campusfind_photos USING(id) ORDER BY stamp DESC')])
  else:self.reply({},404)
 def do_POST(self):
  if not os.getenv('DATABASE_URL'):return self.reply({},503)
  self.path='/'+action(self.path)
  if self.path not in ('/reports','/resolve','/photo'):return self.reply({},404)
  if self.headers.get('Content-Type')!='application/json':return self.reply({},415)
  try:
   size=int(self.headers.get('Content-Length','0'))
   if not 0<size<=1800000:raise ValueError
   d=json.loads(self.rfile.read(size))
   if not isinstance(d,dict):raise ValueError
   img=photo_data(d.pop('photo',None))
   with connect() as c:
    if self.path=='/photo':
     if not c.execute('SELECT 1 FROM campusfind_reports WHERE id=%s AND owner=%s FOR UPDATE',(d['id'],digest(d['token']))).fetchone():return self.reply({},403)
     store(c,d['id'],img)
     answer={}
    elif self.path=='/resolve':
     if not c.execute('DELETE FROM campusfind_reports WHERE id=%s AND owner=%s',(d['id'],digest(d['token']))).rowcount:return self.reply({},403)
     store(c,d['id'],None)
     answer={}
    else:
     validate(d);i=secrets.token_hex(12);token=secrets.token_urlsafe()
     c.execute('INSERT INTO campusfind_reports VALUES(%s,%s,%s,%s)',(i,int(time.time()*1000),digest(token),json.dumps(d)))
     store(c,i,img)
     answer=dict(id=i,token=token)
   self.reply(answer)
  except (OSError,Image.DecompressionBombError,ValueError,TypeError,AssertionError,AttributeError,KeyError,OverflowError,psycopg.DataError):self.reply({},400)

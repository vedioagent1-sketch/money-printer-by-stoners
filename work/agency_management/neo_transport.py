"""Small MCP client for the existing loopback BrowserOS Neo connection."""
import json,urllib.request

class Neo:
 def __init__(self,url='http://127.0.0.1:9010/mcp'):
  if url!='http://127.0.0.1:9010/mcp':raise ValueError('Use the configured local Neo server')
  self.url=url;self.seq=0;self.logical=None
  self.headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
  self.rpc('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'video-factory','version':'1.0.0'}})
 def close(self):
  # Give the browser connection back. Neo keeps a small pool; sessions that are never closed fill it up and every
  # later request fails with "Failed to acquire connection from pool" (4 Dec 2026: 2.5 h of pictures never sent).
  sid=getattr(self,'headers',{}).pop('Mcp-Session-Id',None)
  if sid:
   try:urllib.request.urlopen(urllib.request.Request(self.url,method='DELETE',headers={'Mcp-Session-Id':sid}),timeout=5).close()
   except Exception:pass
 def __enter__(self):return self
 def __exit__(self,*exc):self.close()
 def __del__(self):self.close()
 def rpc(self,method,params):
  self.seq+=1
  req=urllib.request.Request(self.url,data=json.dumps({'jsonrpc':'2.0','id':self.seq,'method':method,'params':params}).encode(),headers=self.headers)
  with urllib.request.urlopen(req,timeout=45) as r:
   if r.headers.get('Mcp-Session-Id'):self.headers['Mcp-Session-Id']=r.headers['Mcp-Session-Id']
   raw=r.read().decode('utf-8');events=[x[5:].strip() for x in raw.splitlines() if x.startswith('data:')]
   data=json.loads(events[-1] if events else raw)
  if 'error' in data:raise RuntimeError(str(data['error']))
  return data.get('result',{})
 def call(self,name,args):
  if self.logical:args={**args,'session':self.logical}
  r=self.rpc('tools/call',{'name':name,'arguments':args})
  sc=r.get('structuredContent',{})
  self.logical=sc.get('session') or r.get('_meta',{}).get('com.browseros.neo/session') or self.logical
  if r.get('isError') or sc.get('ok') is False:raise RuntimeError(json.dumps(r,ensure_ascii=False)[:1600])
  return sc.get('value',sc)
 def run(self,code):return self.call('run',{'code':code,'maxChars':90000,'timeout':30000})

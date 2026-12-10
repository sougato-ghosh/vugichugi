#!/usr/bin/env python3
import json,sys,time,urllib.request,urllib.error
from concurrent.futures import ThreadPoolExecutor
if len(sys.argv) != 3:
 print(f"Usage: {sys.argv[0]} <ip-or-base-url> <test-json>")
 print(f"Example: {sys.argv[0]} 127.0.0.1:8000 night_watch_hard_test.json")
 sys.exit(2)
host=sys.argv[1].rstrip("/")
p=sys.argv[2]
if not host.startswith(("http://", "https://")):
 host="http://"+host
s=json.load(open(p,encoding="utf-8"));u=host+s.get("endpoint","/decide")
def subset(a,x):
 if isinstance(x,dict): return isinstance(a,dict) and all(k in a and subset(a[k],v) for k,v in x.items())
 if isinstance(x,list): return a==x
 return a==x
def call(d):
 time.sleep(d.get("delay_ms",0)/1000);q=urllib.request.Request(u,data=json.dumps(d["event"]).encode(),headers={"Content-Type":"application/json"},method="POST")
 try:
  with urllib.request.urlopen(q,timeout=8) as r: st=r.status;b=json.loads(r.read())
 except urllib.error.HTTPError as z: st=z.code;b=json.loads(z.read())
 except Exception as z:return d["label"],False,{"transport":repr(z)}
 return d["label"],st==d["expected_status"] and subset(b,d["expected_subset"]),{"status":st,"body":b,"expected_status":d["expected_status"],"expected_subset":d["expected_subset"]}
i=ok=bad=0;ds=s["deliveries"]
while i<len(ds):
 g=ds[i].get("parallel_group")
 if g:
  q=[]
  while i<len(ds) and ds[i].get("parallel_group")==g:q.append(ds[i]);i+=1
  with ThreadPoolExecutor(max_workers=len(q)) as ex: rr=list(ex.map(call,q))
 else:rr=[call(ds[i])];i+=1
 for n,pay,detail in rr:
  print(("PASS" if pay else "FAIL"),n)
  if not pay:print(json.dumps(detail,indent=2,ensure_ascii=False))
  ok+=int(pay);bad+=int(not pay)
print(f"\n{ok} passed, {bad} failed");sys.exit(bool(bad))

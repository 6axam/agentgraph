#!/usr/bin/env python3
import argparse, json, os, subprocess, time
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, stderr=subprocess.DEVNULL).strip()

def events(repo):
    p=Path(repo)/'.agentgraph/events.jsonl'
    if not p.exists(): return []
    out=[]
    for line in p.read_text().splitlines():
        try: out.append(json.loads(line))
        except json.JSONDecodeError: pass
    return out

def task_summary(repo):
    tasks={}
    for e in events(repo):
        tid=e.get('task_id','unknown'); t=tasks.setdefault(tid,{'task_id':tid,'agent_id':e.get('agent_id'),'model':e.get('model'),'status':e.get('status','unknown'),'events_count':0,'files':[],'commits':[]})
        t.update({k:v for k,v in e.items() if k in ('status','error','started_at','finished_at','model','agent_id','tests','retries','reviewer') and v is not None}); t['events_count']+=1
        for k in ('files','commits'):
            for x in e.get(k,[]):
                if x not in t[k]: t[k].append(x)
    return list(tasks.values())

def graph(repo):
    fmt='%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s'
    rows=git(repo,'log','--all','--date-order',f'--pretty=format:{fmt}','-n','200').splitlines()
    branches={}
    for line in git(repo,'branch','-a','--contains','HEAD').splitlines(): branches.setdefault(git(repo,'rev-parse','HEAD'),[]).append(line.strip().lstrip('* '))
    commits=[]
    for row in rows:
        p=row.split('\x1f');
        if len(p)<6: continue
        sha,parents,author,email,date,subject=p
        try: stat=git(repo,'show','--format=','--numstat',sha).splitlines(); ins=sum(int(x.split('\t')[0]) for x in stat if x and x.split('\t')[0].isdigit()); dels=sum(int(x.split('\t')[1]) for x in stat if x and x.split('\t')[1].isdigit()); files=len(stat)
        except Exception: ins=dels=files=0
        commits.append({'sha':sha,'short':sha[:8],'parents':parents.split() if parents else [],'author':author,'email':email,'date':date,'subject':subject,'branches':branches.get(sha,[]),'uncommitted':False,'stats':{'files':files,'insertions':ins,'deletions':dels}})
    for t in task_summary(repo):
        if t.get('status') in ('running','started','queued'):
            for f in t.get('files',[]): commits.append({'sha':'working-'+str(abs(hash(f))),'short':'WIP','parents':[],'author':t.get('agent_id') or 'active agent','email':'','date':'','subject':f,'branches':[],'uncommitted':True,'stats':{'files':1,'insertions':0,'deletions':0}})
    return {'repo':str(repo),'commits':commits}

class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,repo=None,**kw): self.repo=Path(repo); super().__init__(*a,directory=str(self.repo/'frontend'),**kw)
    def send_json(self,obj,status=200):
        b=json.dumps(obj).encode(); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        path=self.path.split('?')[0]
        try:
            if path=='/health': return self.send_json({'status':'ok','repo':str(self.repo)})
            if path=='/api/graph': return self.send_json(graph(self.repo))
            if path=='/api/events': return self.send_json({'events':events(self.repo)})
            if path=='/api/tasks':
                return self.send_json({'tasks':task_summary(self.repo)})
            if path=='/api/events/stream':
                self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Cache-Control','no-cache'); self.send_header('Connection','keep-alive'); self.end_headers(); last=0
                for _ in range(30):
                    current=events(self.repo)
                    for e in current[last:]: self.wfile.write(('data: '+json.dumps(e)+'\n\n').encode()); self.wfile.flush()
                    last=len(current); time.sleep(1)
                return
            if path.startswith('/api/commits/'):
                sha=path.rsplit('/',1)[-1]; full=git(self.repo,'rev-parse',sha); data=next(c for c in graph(self.repo)['commits'] if c['sha']==full); return self.send_json({'commit':data,'diff':git(self.repo,'show','--format=fuller',full)})
            return super().do_GET()
        except Exception as e: self.send_json({'error':str(e)},404)
    def log_message(self,*args): pass

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--port',type=int,default=8080); ap.add_argument('--repo',default='.'); a=ap.parse_args(); repo=Path(a.repo).resolve(); server=ThreadingHTTPServer(('',a.port),lambda *x:Handler(*x,repo=repo)); print(f'AgentGraph: http://127.0.0.1:{a.port}'); server.serve_forever()
if __name__=='__main__': main()

"""Generate and compare evidence-conditioned alternatives, then build the scored release.
Run only in an isolated checkout with verified free quota and permitted data processing.
No paid fallback, no automatic retry of a completed run, no changes to the original V3.
"""
import argparse
import getpass
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from batch import atomic
from evidence import Repository, requests
from evaluation.audit import Audit
from hybrid import (CACHE, GEN, JUDGE, GEN_SCHEMA, JUDGE_SCHEMA, MODEL, digest, make_payload,
                    response_json, valid_reply, judge_packet, select_cases, candidate)
from provider import Gateway, Disabled

FIELDS=('attempt_id','ts','model','phase','estimated_input_bound','status','input_tokens','output_tokens','retry','cooldown_until')

def attempts(db,phase):
    return [dict(zip(FIELDS,row)) for row in db.execute('select rowid,* from calls where phase=? order by rowid',(phase,))]

class Live:
    def __init__(self, gateway, phase, path=CACHE):
        self.gateway=gateway; self.phase=phase; self.path=path; self.last=0
        self.cache={'mode':'live-recorded','phase':phase,'model':MODEL,'entries':{},'attempts':[]}
    def save(self):
        self.cache['attempts']=attempts(self.gateway.db,self.phase)
        atomic(self.path,json.dumps(self.cache,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    def call(self, payload, record, name):
        elapsed=time.monotonic()-self.last
        if self.last and elapsed<21: time.sleep(21-elapsed)
        self.last=time.monotonic()
        rec={'request_digest':digest(payload),'response':None,'usage':None,'attempt_ids':[]}
        record[name]=rec
        before={x['attempt_id'] for x in attempts(self.gateway.db,self.phase)}
        try:
            data,usage=self.gateway.invoke(payload,self.phase)
            rec.update(response=data,usage=usage)
        finally:
            rec['attempt_ids']=[x['attempt_id'] for x in attempts(self.gateway.db,self.phase) if x['attempt_id'] not in before]
            self.save()
        return response_json(data)
    def process(self,r,t,c,repo,audit):
        p=c.packet; key=digest(p)
        if key in self.cache['entries']: raise ValueError('Duplicate evidence packet')
        rec={'case_id':r['case_id'],'packet_digest':key,'baseline_edit':c.original,'status':'started','generation':None,'judgment':None}
        self.cache['entries'][key]=rec; self.save()
        stop=False
        try:
            g=self.call(make_payload(GEN,GEN_SCHEMA,p),rec,'generation')
            if not valid_reply(g,p): rec['status']='invalid_generation'
            elif g['action']=='unavailable': rec['status']='no_supported_edit'
            elif g['edit'].strip()==c.original.strip(): rec['status']='equivalent_edit'
            else:
                try:
                    alt=candidate(r,repo,audit,t,c,g['edit'])
                except (ValueError,TypeError,KeyError,IndexError) as exc:
                    rec.update(status='alternative_rejected',validation_error=str(exc)[:500])
                else:
                    jp,label=judge_packet(p,c.original,g['edit'])
                    j=self.call(make_payload(JUDGE,JUDGE_SCHEMA,jp),rec,'judgment')
                    rec['candidate_label']=label
                    if not valid_reply(j,p,True): rec['status']='invalid_judgment'
                    elif j['choice']==label and alt['row']!=t['row']: rec['status']='selected_alternative'
                    elif j['choice']=='neither': rec['status']='both_flagged_for_review'
                    else: rec['status']='baseline_selected'
        except (Disabled,ValueError,TypeError,KeyError,IndexError) as exc:
            rec.update(status='provider_or_parse_stop',error=type(exc).__name__+': '+str(exc)[:300]); stop=True
        finally: self.save()
        return rec['status'],stop

def build_release():
    root=Path(__file__).resolve().parent.parent
    for args in [('code/main.py','--sample'),('code/evaluation/samples.py',),('code/main.py',),('code/evaluation/main.py',),('code/evaluation/package.py',)]:
        subprocess.run([sys.executable,*args],cwd=root,check=True,env={k:v for k,v in os.environ.items() if k in ('PATH','LANG','LC_ALL','HOME')})

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--quota-ledger',type=Path,required=True)
    ap.add_argument('--limit',type=int,default=30)
    ap.add_argument('--confirmed-free',action='store_true'); ap.add_argument('--confirmed-transfer',action='store_true')
    a=ap.parse_args(); os.umask(0o077)
    if not a.confirmed_free or not a.confirmed_transfer or not 1<=a.limit<=30: ap.error('Verified free tier, transfer permission and limit 1..30 are required')
    if CACHE.exists(): raise SystemExit('A live response record already exists. Do not rerun. Use offline code/main.py and evaluator/package.py to finish the existing candidate.')
    if not a.quota_ledger.is_file(): raise SystemExit('Existing pilot quota ledger required; do not create a new one.')
    repo=Repository(); audit=Audit(); selected=select_cases(requests(),repo,a.limit)
    if not selected: raise SystemExit('No eligible cases')
    # This is a local request cap, never a cloud billing change. 12 old pilot attempts
    # plus at most 60 planned calls and 12 reserve slots. Existing ledger is retained.
    config=dict(enabled=True,independent_free_project_check=True,data_transfer_permitted=True,quota_checked=True,verified_until_utc=time.time()+7200,models={MODEL:dict(rpm=5,tpm=40000,rpd=84)},aggregate_rpd=84,reserve=0,recovery_reserve=0)
    phase='hybrid-scored-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())
    print('Selected',len(selected),'eligible requests; at most two calls per case, with existing quota ledger.',flush=True)
    with (a.quota_ledger.parent/'pilot-live.lock').open("a") as live_lock:
        fcntl.flock(live_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        os.environ['GEMINI_API_KEY']=getpass.getpass('Verified free-tier Gemini key (hidden): ')
        if not os.environ['GEMINI_API_KEY']: raise SystemExit('No key; no requests made')
        gw=Gateway(a.quota_ledger,config)
        live=Live(gw,phase)
        try:
            for i,(_,r,t,c) in enumerate(selected,1):
                # Case-level records are written before and after provider operations.
                if len(attempts(gw.db,phase))>=60: print('Planned call budget reached'); break
                status,stop=live.process(r,t,c,repo,audit)
                print(f'{i}/{len(selected)} {r["case_id"]} {status}',flush=True)
                if stop: print('Live calls stopped safely; complete candidate with recorded responses and local fallback.'); break
        except KeyboardInterrupt:
            print('Interrupted; preserve completed records and finish offline.')
            for rec in live.cache['entries'].values():
                if rec['status']=='started': rec['status']='interrupted'
        finally:
            live.save(); gw.db.close(); os.environ.pop('GEMINI_API_KEY',None); repo.db.close(); audit.db.close()
    print('Model response records:',len(live.cache['entries']),'API attempts:',len(live.cache['attempts']),'Selected alternatives:',sum(x['status']=='selected_alternative' for x in live.cache['entries'].values()),flush=True)
    if not live.cache['attempts']: raise SystemExit('No genuine API attempts; retain V3. No hybrid release produced.')
    build_release()
    print('Hybrid release created in isolated checkout. Review quality and compare with V3 before promotion.')

if __name__=='__main__': main()

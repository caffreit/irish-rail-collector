"""Cache immutable trial or weekly evidence for a reproducible offline coverage audit."""
import argparse,concurrent.futures,json,threading
from pathlib import Path

def download(receipt_path,profile,directory,workers=48):
    import boto3
    from botocore.config import Config
    receipt=json.loads(receipt_path.read_text());s=boto3.Session(profile_name=profile,region_name=receipt['region']);s3=s.client('s3',config=Config(max_pool_connections=max(workers,24),retries={'max_attempts':8,'mode':'standard'}));bucket=receipt['Bucket'];prefix=receipt.get('prefix','trials/'+receipt['stack']);directory.mkdir(parents=True,exist_ok=True)
    def keys(subprefix):
        return [o['Key'] for page in s3.get_paginator('list_objects_v2').paginate(Bucket=bucket,Prefix=subprefix) for o in page.get('Contents',[])]
    def batch(ks,label=''):
        items=sorted(set(ks));total=len(items);done=0;lock=threading.Lock()
        def cache(key):
            nonlocal done
            path=directory/'objects'/key
            if not path.exists():
                path.parent.mkdir(parents=True,exist_ok=True);body=s3.get_object(Bucket=bucket,Key=key)['Body'].read();tmp=path.with_suffix(path.suffix+'.download');tmp.write_bytes(body);tmp.replace(path)
            with lock:
                done+=1
                if label and total>=5000 and (done%10000==0 or done==total):
                    print(f'  {label}: {done:,}/{total:,}',flush=True)
            return path
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:return list(pool.map(cache,items))
    poll_paths=batch(keys(prefix+'/polls/'),'polls');polls=[json.loads(p.read_text()) for p in poll_paths]
    print('Cached '+str(len(polls))+' poll manifests',flush=True)
    plan_ref_paths=batch(keys(prefix+'/plan-references/'))
    indexkeys={p['timetable_index_key'] for p in polls if p.get('timetable_index_key')}
    indexkeys.update(json.loads(p.read_text())['index_key'] for p in plan_ref_paths)
    batch(indexkeys)
    batch(keys(prefix+'/timetable-checks/'))
    rawkeys={r['raw_key'] for p in polls for r in p['requests'] if r['source']=='irishrail' and r.get('raw_key')}
    batch(rawkeys,'irishrail');print('Cached '+str(len(rawkeys))+' Irish Rail response bodies',flush=True)
    nta_paths=batch(keys(prefix+'/nta-scoped/'));print('Cached '+str(len(nta_paths))+' NTA scoped snapshots',flush=True)
    settlement_manifests=batch(keys(prefix+'/settlements/'))
    settlement_evidence=batch(keys(prefix+'/settlement-evidence/'))
    daily_reports=batch(keys(prefix+'/daily-reports/'))
    if settlement_manifests or settlement_evidence:
        print(f'Cached {len(settlement_manifests)} settlement manifests, {len(settlement_evidence)} settlement evidence files, {len(daily_reports)} daily reports',flush=True)
    state_pk=prefix+'|state' if 'prefix' in receipt else 'state'
    state=s.client('dynamodb').get_item(TableName=receipt['Table'],Key={'pk':{'S':state_pk}},ConsistentRead=True).get('Item')
    (directory/'state.json').write_text(state['data']['S'] if state else '{}')
    (directory/'receipt.json').write_text(json.dumps(receipt,indent=2))
    inventory={'bucket':bucket,'prefix':prefix,'polls':len(polls),'irishrail_bodies':len(rawkeys),'nta_snapshots':len(nta_paths),'timetable_indexes':sorted(indexkeys),'plan_references':len(plan_ref_paths),'settlement_manifests':len(settlement_manifests),'settlement_evidence':len(settlement_evidence),'daily_reports':len(daily_reports)}
    (directory/'inventory.json').write_text(json.dumps(inventory,indent=2));print(json.dumps(inventory,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--receipt',type=Path,required=True);p.add_argument('--profile',default='dart');p.add_argument('--directory',type=Path,default=Path('data/coverage-audit'));p.add_argument('--workers',type=int,default=48);a=p.parse_args();download(a.receipt,a.profile,a.directory,a.workers)

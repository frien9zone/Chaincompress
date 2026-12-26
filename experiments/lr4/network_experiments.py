"""Actual isolated Anvil + Kubo + FastAPI; SQLite control; raw receipts & HTTP timings."""
import asyncio, json, os, secrets, socket, sqlite3, tempfile, time
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from time import perf_counter
import httpx, pandas as pd, uvicorn
from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import Web3
from threadpoolctl import threadpool_limits
from backend.api import create_app
from backend.server import local_service
from backend.service import authorization_message
from oracle.common import digest, FIXTURES
from oracle.ipfs import Kubo
from oracle.model_oracle import prepare_request
from experiments.lr4.central import create_app as central_app
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'docs/lr4/results'
RATE=1_000_000_000
def save(name,rows): pd.DataFrame(rows).to_csv(OUT/name,index=False)
@contextmanager
def serve(app):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        url=f'http://127.0.0.1:{sock.getsockname()[1]}'
        server=uvicorn.Server(uvicorn.Config(app,log_level='error',proxy_headers=False))
        thread=Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
        deadline=time.monotonic()+15
        while not server.started and time.monotonic()<deadline: time.sleep(.025)
        assert server.started
        try:yield url
        finally:server.should_exit=True;thread.join(10)
def auth(service,owner,original,threshold=9500,nonce=None):
    msg=authorization_message(service.domain,owner.address,digest(original),threshold,nonce or '0x'+secrets.token_hex(32),int(time.time())+240)
    sign=owner.sign_message(encode_typed_data(full_message=msg))
    return {k:str(msg['message'][k]) for k in ('owner','minSsim','nonce','expiresAt')}|{'signature':Web3.to_hex(sign.signature)}
def send(client,original,fields):return client.post('/requests',files={'image':('patch.png',original)},data=fields)
def direct(w3,func,sender,value=0,gas=None):
    opt={'from':sender,'value':value}
    if gas:opt['gas']=gas
    t=perf_counter();h=func.transact(opt);receipt=w3.eth.wait_for_transaction_receipt(h,poll_latency=.01)
    return dict(seconds=perf_counter()-t,gas=int(receipt.gasUsed),tx_hash=receipt.transactionHash.hex(),status=int(receipt.status),block=int(receipt.blockNumber)),receipt
def args_for(registry,record):
    fields=registry.get_function_by_name('registerFile').abi['inputs'][0]['components']
    return tuple(Web3.to_bytes(hexstr=record[x['name']]) if x['type']=='bytes32' else record[x['name']] for x in fields)
def make_record(service,original,owner,index,size=None):
    data, result=prepare_request(service.bundle,original,owner,9500,'hgb')
    record=result['record']
    record['requestId']=Web3.to_hex(digest(f'lr4:{index}'.encode()))
    if size is not None: # payload-length test: metadata only, valid CID but not a compression workflow.
        data=bytes((index+i)%251 for i in range(size))
        record.update(sizeBytes=size,compressedHash=Web3.to_hex(digest(data)),predictedSizeBytes=size)
    record['cid']=service.kubo.add(data); service.kubo.pin(record['cid'])
    return data,record
async def load_wave(url,original,auths):
    limits=httpx.Limits(max_connections=len(auths),max_keepalive_connections=0)
    async with httpx.AsyncClient(base_url=url,timeout=60,trust_env=False,limits=limits) as c:
        async def one(i,f):
            t=perf_counter()
            try:
                r=await c.post('/requests',files={'image':('patch.png',original)},data=f)
                try:j=r.json()
                except Exception:j={}
                err=j.get('error') or {}
                return dict(user=i,seconds=perf_counter()-t,status=r.status_code,code=err.get('code',''),registered=j.get('status')=='registered')
            except httpx.HTTPError as e:return dict(user=i,seconds=perf_counter()-t,status=0,code=type(e).__name__,registered=False)
        t=perf_counter();rows=await asyncio.gather(*(one(i,f) for i,f in enumerate(auths)));wall=perf_counter()-t
        return rows,wall
def main():
    original=(FIXTURES/'original.png').read_bytes()
    with threadpool_limits(limits=1),local_service() as service,serve(create_app(service)) as url,tempfile.TemporaryDirectory() as temp,serve(central_app(Path(temp)/'central.sqlite')) as central_url:
        chain=service.chain; w=chain.web3; a=chain.config['accounts']; registry=chain.contract('FileRegistry');audit=chain.contract('ModelAudit');deal=chain.contract('StorageDeal')
        assert w.eth.chain_id==31337
        # The local-only test cap is enlarged to permit load measurements; no public funds.
        chain.config['spendCapWei']=10**20
        with httpx.Client(base_url=url,trust_env=False,timeout=60) as client,httpx.Client(base_url=central_url,trust_env=False,timeout=60) as central:
            assert client.get('/health').json()['ready']
            # Raw gas for record-count growth. Fresh chain, checkpoints 0,10,50,100; exact count tracked.
            gas=[];count=0
            for n in [0,10,50,100]:
                while count<n:
                    _,r=make_record(service,original,a['owner'],f'seed-{count}')
                    d,_=direct(w,registry.functions.registerFile(args_for(registry,r)),a['oracle']);assert d['status']==1;count+=1
                for rep in range(5):
                    _,r=make_record(service,original,a['owner'],f'count-{n}-{rep}')
                    d,_=direct(w,registry.functions.registerFile(args_for(registry,r)),a['oracle']);assert d['status']==1
                    gas.append({'experiment':'records','level':n,'records_before':count,'repeat':rep,'payload_bytes':r['sizeBytes'],**d});count+=1
            for n in [512,4096,65536,262144]:
                for rep in range(5):
                    # Construct genuine payload and genuine CID; quality fields are fixture values for isolated metadata test.
                    payload=bytes((i+rep)%251 for i in range(n)); _,r=prepare_request(service.bundle,original,a['owner'],9500,'hgb');r=r['record']
                    r.update(requestId=Web3.to_hex(digest(f'bytes-{n}-{rep}'.encode())),sizeBytes=n,compressedHash=Web3.to_hex(digest(payload)),predictedSizeBytes=n,cid=service.kubo.add(payload))
                    d,_=direct(w,registry.functions.registerFile(args_for(registry,r)),a['oracle']);assert d['status']==1
                    gas.append({'experiment':'bytes','level':n,'records_before':count,'repeat':rep,'payload_bytes':n,**d});count+=1
            save('gas_local.csv',gas);print('gas',len(gas),flush=True)
            # Versions registered in real chain, existing HGB plus real Ridge artifact hash.
            ridge_digest=digest((ROOT/'ml/artifacts/lr3-ridge-v1.joblib').read_bytes());ridge_id=digest(b'lr3-ridge-v1')
            rec,_=direct(w,audit.functions.registerModel(ridge_id,ridge_digest),a['admin'])
            assert audit.functions.getModel(ridge_id).call()[0]==ridge_digest
            hgb_id=Web3.to_bytes(hexstr=service.model()['modelId']);hv=audit.functions.getModel(hgb_id).call()
            (OUT/'model_versions.json').write_text(json.dumps({'hgb':{'model_id':hgb_id.hex(),'hash':hv[0].hex(),'active':hv[1]},'ridge':{'model_id':ridge_id.hex(),'hash':ridge_digest.hex(),'active':True,**rec},'chain_id':31337,'contract':audit.address},indent=2))
            # Full pipeline: actual encoding, Kubo, registration, offer, simulated wait, accept, settle, withdraw, audit.
            full=[]; centered=[]
            for rep in range(8):
                begin=perf_counter();t=perf_counter();payload,r=prepare_request(service.bundle,original,a['owner'],9500,'hgb');r=r['record'];r['requestId']=Web3.to_hex(digest(f'full-{rep}'.encode())); preview=perf_counter()-t
                t=perf_counter();r['cid']=service.kubo.add(payload);service.kubo.pin(r['cid']);assert service.kubo.get(r['cid'])==payload;ipfs=perf_counter()-t
                reg,receipt=direct(w,registry.functions.registerFile(args_for(registry,r)),a['oracle'])
                deadline=w.eth.get_block('latest').timestamp+600;value=r['sizeBytes']*RATE
                cre,receipt=direct(w,deal.functions.createDeal(Web3.to_bytes(hexstr=r['requestId']),a['provider'],RATE,2,deadline),a['owner'],value)
                event=deal.events.DealCreated().process_receipt(receipt)[0];did=event['args']['dealId']
                main_seconds=perf_counter()-begin
                ac,_=direct(w,deal.functions.acceptDeal(did),a['provider'])
                w.provider.make_request('evm_increaseTime',[3]);w.provider.make_request('evm_mine',[])
                st,_=direct(w,deal.functions.settleDeal(did),a['owner']);wd,_=direct(w,deal.functions.withdraw(),a['provider'])
                au,_=direct(w,registry.functions.auditFile(Web3.to_bytes(hexstr=r['requestId']),r['actualSsim'],digest(payload)),a['auditor'])
                assert all(x['status']==1 for x in (reg,cre,ac,st,wd,au))
                assert registry.functions.getFile(Web3.to_bytes(hexstr=r['requestId'])).call()[0]==Web3.to_bytes(hexstr=r['requestId'])
                full.append(dict(repeat=rep,preview_seconds=preview,ipfs_seconds=ipfs,register_seconds=reg['seconds'],create_seconds=cre['seconds'],main_seconds=main_seconds,accept_seconds=ac['seconds'],settle_seconds=st['seconds'],withdraw_seconds=wd['seconds'],audit_seconds=au['seconds'],full_seconds=perf_counter()-begin,register_gas=reg['gas'],create_gas=cre['gas'],total_gas=sum(x['gas'] for x in (reg,cre,ac,st,wd,au)),size_bytes=len(payload),actual_ssim=r['actualSsim']/10000,storage_fee_wei=value,register_tx=reg['tx_hash'],create_tx=cre['tx_hash']))
                t=perf_counter();response=central.post('/storage',json={'record':r,'payload_hex':payload.hex(),'rate':RATE});dt=perf_counter()-t
                assert response.status_code==200,response.text
                centered.append(dict(repeat=rep,central_write_seconds=dt,blockchain_write_seconds=ipfs+reg['seconds']+cre['seconds'],central_end_to_end_seconds=preview+dt,blockchain_end_to_end_seconds=main_seconds,central_gas=0,blockchain_gas=reg['gas']+cre['gas'],bytes=len(payload)))
            save('full_scenario.csv',full);save('central_compare.csv',centered)
            db=Path(temp)/'central.sqlite';recordid=r['requestId']
            with sqlite3.connect(db) as conn:
                conn.execute('UPDATE files SET data=?, sha=? WHERE id=?',(b'tampered','f'*64,recordid))
                changed=conn.execute('SELECT sha,data FROM files WHERE id=?',(recordid,)).fetchone()
            (OUT/'central_tamper.json').write_text(json.dumps({'administrator_update_succeeded':changed[1]==b'tampered','chain_registered_hash_unchanged':registry.functions.getFile(Web3.to_bytes(hexstr=recordid)).call()[3].hex()==r['compressedHash'][2:],'note':'SQLite administrator can also recompute metadata; independent chain record remains unchanged.'},indent=2))
            print('scenario comparisons',len(full),flush=True)
            # Load bursts: all signatures generated before timing, unique wallet for distinct request IDs.
            load=[];waves=[]
            for level in [10,50,100,150]:
                for rep in range(5):
                    fs=[auth(service,Account.create(),original) for _ in range(level)]
                    rr,wall=asyncio.run(load_wave(url,original,fs))
                    for v in rr:load.append(dict(level=level,repeat=rep,**v))
                    ok=sum(v['registered'] for v in rr);waves.append(dict(level=level,repeat=rep,seconds=wall,successful=ok,requests_per_s=level/wall,registered_per_s=ok/wall,p50_seconds=float(pd.Series([v['seconds'] for v in rr]).quantile(.5)),p95_seconds=float(pd.Series([v['seconds'] for v in rr]).quantile(.95)),busy=sum(v['code']=='oracle_busy' for v in rr)))
                    print('load',level,rep,ok,round(wall,3),flush=True)
                    save('load_raw.csv',load);save('load_waves.csv',waves)
            # Security and failure checks on actual HTTP + contract state, five rounds.
            tests=[]
            def check(name,rep,passed,details):tests.append(dict(test=name,repeat=rep,passed=bool(passed),details=str(details)))
            for rep in range(5):
                owner=Account.create();fields=auth(service,owner,original)
                before=w.eth.block_number
                bad=fields|{'owner':Account.create().address}
                response=send(client,original,bad);check('forged_signature',rep,response.status_code==401 and w.eth.block_number==before,response.status_code)
                response=send(client,b'not an image',fields);check('invalid_image',rep,response.status_code in (415,422) and w.eth.block_number==before,response.status_code)
                response=send(client,original,fields); assert response.status_code==201,response.text
                result=response.json();b=w.eth.block_number
                repeat=send(client,original,fields);check('replay',rep,repeat.status_code==200 and w.eth.block_number==b,repeat.status_code)
                file_id=result['fileId'];badbytes=client.get(f'/files/{file_id}/content').content+b'x';badresult=client.post(f'/files/{file_id}/integrity',files={'file':('tampered.png',badbytes)}).json()
                check('tampering',rep,not badresult['accepted'],badresult)
                _,r=make_record(service,original,a['owner'],f'attack-{rep}')
                b=w.eth.block_number;d,_=direct(w,registry.functions.registerFile(args_for(registry,r)),a['owner'],gas=600000)
                check('unauthorized_oracle',rep,d['status']==0 and w.eth.block_number==b+1,d['tx_hash'])
                r['actualSsim']=9000;d,_=direct(w,registry.functions.registerFile(args_for(registry,r)),a['oracle'],gas=600000)
                check('rejected_transaction',rep,d['status']==0,d['tx_hash'])
                # API returns retryable when oracle paused; same input registered after recovery with fresh nonce.
                direct(w,registry.functions.pause(),a['admin']);owner=Account.create()
                resp=send(client,original,auth(service,owner,original));direct(w,registry.functions.unpause(),a['admin'])
                retry=send(client,original,auth(service,owner,original))
                check('oracle_unavailable',rep,resp.status_code==503 and retry.status_code==201,(resp.status_code,retry.status_code))
                # Real closed localhost endpoint: no fabricated Kubo reply.
                saved=service.kubo
                with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
                service.kubo=Kubo(f'http://127.0.0.1:{port}',timeout=.2);owner=Account.create()
                resp=send(client,original,auth(service,owner,original));service.kubo=saved
                retry=send(client,original,auth(service,owner,original))
                check('ipfs_unavailable',rep,resp.status_code==503 and retry.status_code==201,(resp.status_code,retry.status_code))
                print('security',rep,flush=True);save('security.csv',tests)
            assert all(t['passed'] for t in tests),[t for t in tests if not t['passed']]
if __name__=='__main__':main()

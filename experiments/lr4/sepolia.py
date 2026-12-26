"""Opt-in public testnet benchmark; never logs secrets, enforces Sepolia + total test ETH cap.
Environment: LR4_RPC_URL, LR4_TEST_PRIVATE_KEY. Five file+deal pairs with identical contract artifacts.
"""
import base64,csv,hashlib,json,os,time
from pathlib import Path
from web3 import Web3
from eth_account import Account
from ml.predict import load_model
from oracle.common import FIXTURES,digest
from oracle.model_oracle import prepare_request
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'docs/lr4/results'
CAP=10**16  # 0.01 test ETH maximum estimated spend, no Mainnet
def main():
    if os.environ.get('LR4_SEPOLIA_CONFIRM')!='yes':raise SystemExit('Explicit Sepolia confirmation required')
    kw={'timeout':20}
    if os.getenv('CODEX_PROXY_CERT'):kw['verify']=os.environ['CODEX_PROXY_CERT']
    w=Web3(Web3.HTTPProvider(os.environ['LR4_RPC_URL'],request_kwargs=kw))
    assert w.eth.chain_id==11155111,'Sepolia only'
    wallet=Account.from_key(os.environ['LR4_TEST_PRIVATE_KEY']);a=wallet.address
    assert w.eth.get_transaction_count(a,'pending')==w.eth.get_transaction_count(a,'latest')
    nonce=w.eth.get_transaction_count(a);budget=0;rows=[]
    path=OUT/'sepolia_latency.csv'
    if path.exists():
        if os.environ.get('LR4_SEPOLIA_RESUME')!='yes':raise SystemExit('Existing results; set explicit resume only after inspecting tx receipts')
        with path.open() as f:
            rows=[{**r,'repeat':int(r['repeat']),'gas':int(r['gas']),'gas_price_wei':int(r['gas_price_wei']),'status':int(r['status']),'block':int(r['block']),'seconds':float(r['seconds']),'submitted_unix':float(r['submitted_unix']),'observed_unix':float(r['observed_unix'])} for r in csv.DictReader(f)]
        for row in rows:
            assert row['status']==1 and w.eth.get_transaction_receipt('0x'+row['tx_hash'].removeprefix('0x')).status==1
        budget=sum(r['gas']*r['gas_price_wei'] for r in rows)
    def send(call,name,rep,value=0):
        nonlocal nonce,budget
        assert w.eth.chain_id==11155111
        prior=next((r for r in rows if r['operation']==name and r['repeat']==rep),None)
        if prior:return w.eth.get_transaction_receipt('0x'+prior['tx_hash'].removeprefix('0x'))
        # A load-balanced RPC may briefly lag behind the receipt node. Retry only read-only estimation.
        for attempt in range(8):
            try:
                gas=int(call.estimate_gas({'from':a,'value':value})*1.25)+10000
                break
            except Exception:
                if attempt==7:raise
                time.sleep(2)
        base=int(w.eth.get_block('latest').baseFeePerGas);tip=100_000_000;fee=max(2*base+tip,tip)
        worst=gas*fee+value
        if budget+worst>CAP or w.eth.get_balance(a)<worst:raise RuntimeError('Test ETH cap/balance')
        tx=call.build_transaction({'from':a,'nonce':nonce,'gas':gas,'maxPriorityFeePerGas':tip,'maxFeePerGas':fee,'chainId':11155111,'value':value})
        signed=wallet.sign_transaction(tx)
        t=time.perf_counter();h=w.eth.send_raw_transaction(signed.raw_transaction);submitted=time.time()
        print(name,rep,h.hex(),flush=True)
        budget+=worst;nonce+=1
        receipt=w.eth.wait_for_transaction_receipt(h,timeout=180,poll_latency=1)
        elapsed=time.perf_counter()-t
        row=dict(operation=name,repeat=rep,seconds=elapsed,gas=int(receipt.gasUsed),status=int(receipt.status),tx_hash=h.hex(),block=receipt.blockNumber,gas_price_wei=int(receipt.effectiveGasPrice),submitted_unix=submitted,observed_unix=time.time())
        rows.append(row)
        with path.open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=row.keys());writer.writeheader();writer.writerows(rows)
        if receipt.status!=1: raise RuntimeError(f'{name} reverted; stopping')
        return receipt
    def deploy(name,params):
        obj=json.loads((ROOT/f'out/{name}.sol/{name}.json').read_text())
        factory=w.eth.contract(abi=obj['abi'],bytecode=obj['bytecode']['object'])
        r=send(factory.constructor(*params),'deploy_'+name,-1)
        return w.eth.contract(address=r.contractAddress,abi=obj['abi'])
    audit=deploy('ModelAudit',[a]);reg=deploy('FileRegistry',[audit.address,a,a,a]);deal=deploy('StorageDeal',[reg.address,a])
    modelid=digest(b'lr3-hgb-v1')
    artifact=ROOT/'ml/artifacts/lr3-hgb-v1.joblib'; artifact_hash=digest(artifact.read_bytes())
    send(audit.functions.grantRole(audit.functions.REGISTRY_ROLE().call(),reg.address),'grant_role',-1)
    send(audit.functions.registerModel(modelid,artifact_hash),'register_model',-1)
    bundle=load_model(artifact,artifact_hash.hex())
    for i in range(5):
        payload,meta=prepare_request(bundle,(FIXTURES/'original.png').read_bytes(),a,9500,'hgb')
        r=meta['record'];r['requestId']=Web3.to_hex(digest(f'lr4-sepolia-{reg.address}-{i}'.encode()))
        # CIDv1 raw multihash of synthetic, small payload; no claim of public IPFS availability.
        r['cid']='b'+base64.b32encode(b'\x01\x55\x12\x20'+hashlib.sha256(payload).digest()).decode().lower().rstrip('=')
        fields=reg.get_function_by_name('registerFile').abi['inputs'][0]['components']
        args=tuple(Web3.to_bytes(hexstr=r[f['name']]) if f['type']=='bytes32' else r[f['name']] for f in fields)
        send(reg.functions.registerFile(args),'registerFile',i)
        block=w.eth.get_block('latest')
        # Test agreement created with nominal 1 wei/byte; don't simulate settlement on public chain.
        send(deal.functions.createDeal(Web3.to_bytes(hexstr=r['requestId']),a,1,1,block.timestamp+3600),'createDeal',i,r['sizeBytes'])
    (OUT/'sepolia_deployment.json').write_text(json.dumps({'chain_id':11155111,'addresses':{'ModelAudit':audit.address,'FileRegistry':reg.address,'StorageDeal':deal.address},'model_hash':artifact_hash.hex(),'estimated_spend_ceiling_wei':budget,'actual_gas_cost_wei':sum(r['gas']*r['gas_price_wei'] for r in rows),'scope':'Five registerFile/createDeal pairs; gas price and test ETH only; synthetic fixture, no public IPFS pin; roles held by same test wallet; no Mainnet.'},indent=2))
if __name__=='__main__':main()

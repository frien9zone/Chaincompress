"""Capture live local UI via a test-only EIP-1193 bridge to unlocked Anvil accounts.
Run API and Vite first. This is not a MetaMask extension, and refuses public RPC.
"""
import json, os
from pathlib import Path
from urllib.parse import urlparse
import httpx
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'docs/lr4/figures'
def main():
    with httpx.Client(trust_env=False,timeout=30) as c:
        model=c.get('http://127.0.0.1:8000/model').json();rpc=model['rpcUrl']
        assert urlparse(rpc).hostname=='127.0.0.1'
        def call(method,params=[]):
            r=c.post(rpc,json={'jsonrpc':'2.0','id':1,'method':method,'params':params}).json()
            if 'error' in r:raise RuntimeError(str(r['error']))
            return r['result']
        assert int(call('eth_chainId'),16)==31337
        owner=call('eth_accounts')[3]
        def bridge(method,params):
            if method in ('eth_requestAccounts','eth_accounts'):return [owner]
            if method in ('wallet_switchEthereumChain','wallet_addEthereumChain'):return None
            return call(method,params)
        with sync_playwright() as p:
            b=p.chromium.launch(executable_path=os.environ.get('LR4_CHROMIUM','/usr/bin/chromium'),headless=True,args=['--no-sandbox'])
            page=b.new_page(viewport={'width':1440,'height':1000},device_scale_factor=1)
            page.expose_function('lr4RPC',bridge)
            page.add_init_script("""window.ethereum={isMetaMask:true,request:({method,params=[]})=>window.lr4RPC(method,params),on:()=>{},removeListener:()=>{}};""")
            page.goto('http://127.0.0.1:5173/')
            page.get_by_text('Anvil · 31337',exact=True).wait_for(timeout=20000)
            page.locator('input[type=file]').set_input_files(str(ROOT/'oracle/fixtures/original.png'))
            page.get_by_role('button',name='Підписати й стиснути').click(timeout=15000)
            page.get_by_text('Порівняння з JPEG 85',exact=True).wait_for(timeout=30000)
            page.screenshot(path=str(OUT/'18-live-ui.png'),full_page=True)
            page.get_by_role('button',name='Моніторинг').click()
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT/'19-live-monitor.png'),full_page=True)
            page.goto('http://127.0.0.1:8000/docs');page.wait_for_timeout(1300)
            page.screenshot(path=str(OUT/'20-live-swagger.png'),full_page=True)
            b.close()
if __name__=='__main__':main()

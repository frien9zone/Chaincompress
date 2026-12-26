"""Generate Ukrainian figures, descriptive aggregates, and prospective cost scenarios."""
import json, os, platform
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np,pandas as pd
from ml.predict import load_model,predict_rows
from experiments.lr4.ml_experiments import split_grid
from threadpoolctl import threadpool_limits
ROOT=Path(__file__).resolve().parents[2];R=ROOT/'docs/lr4/results';F=ROOT/'docs/lr4/figures';F.mkdir(exist_ok=True)
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':11,'axes.spines.top':False,'axes.spines.right':False,'axes.grid':True,'grid.alpha':.22,'figure.facecolor':'white','axes.axisbelow':True})
C=['#255c91','#1a9c92','#da8e3b','#8b79ad']
def load(n):return pd.read_csv(R/n)
def finish(fig,name):fig.tight_layout();fig.savefig(F/(name+'.png'),dpi=165,bbox_inches='tight');plt.close(fig)
def plot_group(df,group,col,xlabel,ylabel,name,*,zero=False):
    x=df.groupby(group)[col].agg(['mean','std']);fig,ax=plt.subplots(figsize=(7.1,3.35));ax.errorbar(range(len(x)),x['mean'],yerr=x['std'].fillna(0),fmt='o-',color=C[0],capsize=4,lw=2);ax.set_xticks(range(len(x)),x.index);ax.set(xlabel=xlabel,ylabel=ylabel); 
    if zero:ax.set_ylim(bottom=0)
    finish(fig,name)
def bar(labels,v,ylabel,name):
    fig,ax=plt.subplots(figsize=(7.1,3.35));bars=ax.bar(labels,v,color=C[:len(v)]);ax.set_ylabel(ylabel);ax.bar_label(bars,fmt='%.3g',padding=3);ax.set_ylim(0,max(v)*1.20);finish(fig,name)
def main():
    m=json.load(open(R/'ml_summary.json'));gas=load('gas_local.csv');full=load('full_scenario.csv');cent=load('central_compare.csv');loadw=load('load_waves.csv');ft=load('feature_noise.csv');pix=load('pixel_noise.csv');curve=load('learning_curve.csv');prev=load('preview.csv');sec=load('security.csv');adv=load('adversarial.csv')
    plot_group(gas.query('experiment=="records"'),'level','gas','Кількість записів до серії','registerFile, gas','01-gas-records')
    plot_group(gas.query('experiment=="bytes"'),'level','gas','Розмір даних поза ланцюгом, Б','registerFile, gas','02-gas-bytes')
    plot_group(loadw,'level','p95_seconds','Одночасні клієнти','P95 затримки HTTP, с','03-load-latency',zero=True)
    plot_group(loadw,'level','registered_per_s','Одночасні клієнти','Успішні реєстрації/с','04-load-throughput',zero=True)
    fig,ax=plt.subplots(figsize=(7.1,3.35));labels=['Прев’ю','IPFS','Реєстр','Угода','Прийняття','Розрахунок','Виплата','Аудит'];cols=['preview_seconds','ipfs_seconds','register_seconds','create_seconds','accept_seconds','settle_seconds','withdraw_seconds','audit_seconds'];ax.bar(labels,full[cols].mean()*1000,color=C[0],yerr=full[cols].std()*1000,capsize=3);ax.tick_params(axis='x',rotation=25);ax.set_ylabel('Середнє ± SD, мс');finish(fig,'05-components')
    methods=list(m['methods']);label={'ridge':'Ridge','hgb':'HGB','jpeg85':'JPEG 85','oracle':'Перебір'}
    bar([label[x] for x in methods],[m['methods'][x]['accept_rate']*100 for x in methods],'Прийнято, % від 300','06-acceptance')
    pol=load('ml_policies.csv');joint=pol[pol.method=='jpeg85'].query('accepted == True').patch_id
    common=pol[pol.patch_id.isin(joint)&pol.accepted]
    bar([label[x] for x in methods],[common[common.method==x].size_bytes.mean() for x in methods],'Середній розмір, Б (261 спільний фрагмент)','07-size')
    bar(['Ridge','HGB'],[m['regression'][x]['ssim']['mae'] for x in ['ridge','hgb']],'MAE прогнозу SSIM','08-mae')
    plot_group(ft,'level_sd','mae','Збурення ознак, SD Train','MAE SSIM','09-feature-noise',zero=True)
    plot_group(pix,'sigma_px','size_bytes','Шум у пікселях, σ (0–255)','Розмір прийнятого файла, Б','10-pixel-noise',zero=True)
    plot_group(curve,'sources','ssim_mae','Навчальні джерела','MAE SSIM на незмінному Test','11-learning',zero=True)
    plot_group(curve,'sources','size_mae','Навчальні джерела','MAE розміру, Б','12-learning-bytes',zero=True)
    fig,ax=plt.subplots(figsize=(7.1,3.35));ax.boxplot([cent.central_write_seconds*1000,cent.blockchain_write_seconds*1000],tick_labels=['HTTP + SQLite','IPFS + EVM'],patch_artist=True,boxprops={'facecolor':'#c3dbe8'});ax.set_ylabel('Запис файла та угоди, мс');finish(fig,'13-central-latency')
    bar(['SQLite','IPFS + EVM'],[0,float((full.register_gas+full.create_gas).mean())],'Газ на запис і створення угоди','14-central-gas')
    fig,ax=plt.subplots(figsize=(7.1,3.35));ax.hist(prev.seconds*1000,bins=20,color=C[0]);ax.axvline(prev.seconds.quantile(.95)*1000,color=C[2],ls='--',label='P95');ax.set(xlabel='Перевірене прев’ю, мс',ylabel='Фрагменти');ax.legend();finish(fig,'15-preview')
    bar(['Чистий вхід','Змагальне збурення'],[float(ft.query('level_sd==0').first_below_threshold.mean()),float(adv.first_below_threshold.mean())],'Невдалий перший прогноз, з 300','16-adversarial')
    local=full[['register_seconds','create_seconds']]
    sep=load('sepolia_latency.csv') if (R/'sepolia_latency.csv').exists() else pd.DataFrame()
    ops=sep[sep.operation.isin(['registerFile','createDeal'])] if len(sep) else sep
    if len(ops):
        fig,ax=plt.subplots(figsize=(7.1,3.35));data=[local.register_seconds, local.create_seconds];labels=['Anvil\nregister','Anvil\ncreate']
        for op in ['registerFile','createDeal']:
            v=ops.query('operation==@op').seconds
            if len(v):data.append(v);labels.append('Sepolia\n'+('register' if op=='registerFile' else 'create'))
        ax.boxplot(data,tick_labels=labels,patch_artist=True,boxprops={'facecolor':'#c3dbe8'});ax.set_yscale('log');ax.set_ylabel('Очікування receipt, с (log)');finish(fig,'17-network-latency')
    # N03 on the exact frozen model and held-out rows.
    df=pd.read_csv(ROOT/'data/processed/div2k_measurements.csv');_,x,y=split_grid(df.query('split=="test"'))
    b=load_model(ROOT/'ml/artifacts/lr3-hgb-v1.joblib',m['metadata']['hgb']['sha256']);p=predict_rows(b['models'],x.reshape(-1,9));actual=y.reshape(-1,2)
    rel=float(np.median(np.abs(p[:,1]-actual[:,1])/actual[:,1])*100)
    s={'n03_median_ape_pct':rel,'preview_p95_s':float(prev.seconds.quantile(.95)),'preview_p50_s':float(prev.seconds.median()),'preview_accepted':int(prev.accepted.sum()),'local_pair_gas_mean':float((full.register_gas+full.create_gas).mean()),'local_pair_gas_max':int((full.register_gas+full.create_gas).max()),'local_full_gas_mean':float(full.total_gas.mean()),'local_main_mean_s':float(full.main_seconds.mean()),'local_full_mean_s':float(full.full_seconds.mean()),'central_mean_s':float(cent.central_write_seconds.mean()),'chain_write_mean_s':float(cent.blockchain_write_seconds.mean()),'local_register_median_s':float(full.register_seconds.median()),'local_create_median_s':float(full.create_seconds.median()),'load_total':int(loadw.level.sum()),'load_registered':int(loadw.successful.sum()),'busy':int(loadw.busy.sum()),'security_passed':int(sec.passed.sum()),'security_total':len(sec),'sepolia':{op:{'n':len(v),'median_s':float(v.seconds.median()),'min_s':float(v.seconds.min()),'max_s':float(v.seconds.max()),'mean_gas':float(v.gas.mean())} for op,v in ops.groupby('operation')} if len(ops) else {}}
    (R/'summary.json').write_text(json.dumps(s,ensure_ascii=False,indent=2))
    # Explicit hypothetical price assumptions, not network quotations. Storage fee separately.
    costs=[]
    for network,gwei,extra in [('Ethereum L1 low',10,0),('Ethereum L1 high',50,0),('L2 illustrative',.1,.00002)]:
        cost=s['local_pair_gas_mean']*gwei*1e-9+extra
        costs.append(dict(network=network,assumed_gwei=gwei,assumed_l1_data_fee_eth=extra,gas_units=s['local_pair_gas_mean'],eth_per_operation=cost,eth_per_30000_operations=cost*30000,usd_per_operation_at_assumed_2000=cost*2000,usd_per_month_at_assumed_2000=cost*30000*2000))
    pd.DataFrame(costs).to_csv(R/'cost_scenarios.csv',index=False)
    print(json.dumps(s,ensure_ascii=False,indent=2))
if __name__=='__main__':
    with threadpool_limits(limits=1):main()

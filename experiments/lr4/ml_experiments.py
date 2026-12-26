"""LR4 test-only comparison, grouped bootstrap, perturbation and learning curve."""
import argparse, csv, hashlib, json, platform, time, warnings
from pathlib import Path
import numpy as np
import pandas as pd
import sklearn, joblib
from sklearn.exceptions import InconsistentVersionWarning
from threadpoolctl import threadpool_limits
from ml.predict import CONFIGS, candidate_order, predict_rows
from ml.prepare_data import FEATURE_RANGES, MODEL_INPUTS
from ml.train import estimator, regression

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'docs/lr4/results'
TARGETS=('ssim','size_bytes')
SEED=42
LIMIT=.95
def filehash(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save(name,data): (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
def rows(df):
    return np.column_stack([df[c] for c in [*FEATURE_RANGES,'quality']]+[(df.codec==c).astype(int) for c in ('JPEG','WEBP','AVIF')]).astype(float)
def split_grid(df):
    ix={c:i for i,c in enumerate(CONFIGS)}
    df=df.copy()
    df['config_order']=[ix[(c,q)] for c,q in zip(df.codec,df.quality)]
    df=df.sort_values(['source_id','patch_id','config_order'])
    assert df.groupby('patch_id').size().eq(12).all()
    return df,rows(df).reshape(-1,12,9),df[['ssim','size_bytes']].to_numpy().reshape(-1,12,2)
def metrics(y,p):
    return {t:{k:float(v) for k,v in regression(y[:,i],p[:,i]).items()} for i,t in enumerate(TARGETS)}
def choose(obs,order):
    o=np.take_along_axis(obs,order[...,None],axis=1)
    passed=o[...,0]>=LIMIT
    good=passed.any(axis=1)
    first=passed.argmax(axis=1)
    picked=o[np.arange(len(o)),first]
    picked[~good]=np.nan
    return picked, np.where(good,first+1,12)
def policy(bundle,x,y):
    p=predict_rows(bundle['models'], x.reshape(-1,9)).reshape(y.shape)
    order=candidate_order(p,bundle['margin'],LIMIT)
    picked,attempts=choose(y,order)
    return p,picked,attempts,order
def summary(picked,attempts):
    ok=np.isfinite(picked[:,0])
    return {'accepted':int(ok.sum()),'total':len(ok),'accept_rate':float(ok.mean()),'mean_bytes':float(np.nanmean(picked[:,1])),'mean_ssim':float(np.nanmean(picked[:,0])),'median_attempts':float(np.median(attempts)),'mean_attempts':float(attempts.mean())}
def bootstrap(groups,func,n=2000):
    rng=np.random.default_rng(SEED); u=np.unique(groups)
    index=[np.where(groups==g)[0] for g in u]
    xs=[float(func(np.concatenate([index[i] for i in rng.integers(0,len(u),len(u))]))) for _ in range(n)]
    return {'value':float(func(np.arange(len(groups)))),'ci95':np.quantile(xs,[.025,.975]).tolist(),'resamples':n}
def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--csv',type=Path,default=ROOT/'data/processed/div2k_measurements.csv');args=parser.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    df=pd.read_csv(args.csv)
    assert filehash(args.csv)=='d7673c6c3e614c8ce614883d7e4ff9c6a94c9347f09d01155aefe89586501e3e'
    assert len(df)==24000
    sets={k:set(df.loc[df.split==k,'source_id']) for k in ('train','validation','test')}
    assert all(not sets[a]&sets[b] for a,b in [('train','validation'),('train','test'),('validation','test')])
    train,xt,yt=split_grid(df[df.split=='train'])
    test,x,y=split_grid(df[df.split=='test'])
    src=test.source_id.to_numpy()[::12]; ids=test.patch_id.to_numpy()[::12]
    selections=json.load(open(ROOT/'docs/lr3/results/selection.json'))['families']
    info={'csv_sha256':filehash(args.csv),'rows':len(df),'sources':{k:len(v) for k,v in sets.items()},'test_patches':len(src),'sklearn':sklearn.__version__,'python':platform.python_version(),'bootstrap_runs':2000}
    bundles={}
    for family in ['ridge','hgb']:
        p=ROOT/f'ml/artifacts/lr3-{family}-v1.joblib'
        assert filehash(p)==selections[family]['sha256']
        with warnings.catch_warnings(record=True) as caught: bundles[family]=joblib.load(p)
        info[family]={'sha256':filehash(p),'warnings':sorted(set(str(w.message) for w in caught))}
    preds={}; picks={}; attempts={}
    for f,b in bundles.items():
        preds[f],picks[f],attempts[f],_=policy(b,x,y)
    j=CONFIGS.index(('JPEG',85)); picks['jpeg85']=y[:,j,:].copy(); picks['jpeg85'][picks['jpeg85'][:,0]<LIMIT]=np.nan
    attempts['jpeg85']=np.ones(len(src))
    picks['oracle'],attempts['oracle']=choose(y,np.argsort(y[...,1],axis=1))
    # Oracle's exhaustive offline search evaluates all 12.
    attempts['oracle']=np.full(len(src),12)
    result={'metadata':info,'regression':{f:metrics(y.reshape(-1,2),preds[f].reshape(-1,2)) for f in bundles},
        'methods':{f:summary(picks[f],attempts[f]) for f in picks}}
    # Paired grouped CI: baseline comparison only on jointly admissible images.
    def diff_bytes(ix):
        a,b=picks['hgb'][ix,1],picks['jpeg85'][ix,1]; ok=np.isfinite(a)&np.isfinite(b)
        return 100*(1-a[ok].sum()/b[ok].sum())
    result['paired']={'hgb_vs_jpeg_saving_pct':bootstrap(src,diff_bytes),
        'hgb_minus_ridge_mae_ssim':bootstrap(src,lambda ix:np.abs(preds['hgb'][ix,:,0]-y[ix,:,0]).mean()-np.abs(preds['ridge'][ix,:,0]-y[ix,:,0]).mean()),
        'hgb_minus_ridge_mae_bytes':bootstrap(src,lambda ix:np.abs(preds['hgb'][ix,:,1]-y[ix,:,1]).mean()-np.abs(preds['ridge'][ix,:,1]-y[ix,:,1]).mean()),
        'common_patches':int(np.sum(np.isfinite(picks['hgb'][:,1])&np.isfinite(picks['jpeg85'][:,1])))}
    records=[]
    for f in picks:
        for i in range(len(src)):
            records.append(dict(method=f,source_id=int(src[i]),patch_id=ids[i],accepted=bool(np.isfinite(picks[f][i,0])),size_bytes=picks[f][i,1],ssim=picks[f][i,0],attempts=int(attempts[f][i])))
    pd.DataFrame(records).to_csv(OUT/'ml_policies.csv',index=False)
    save('ml_summary.json',result)
    print('ML summary',result['methods'],result['paired'],flush=True)
    # Distort *features*, not pixels; unchanged true measurements isolate extraction/tamper error.
    # Noise standard deviations are measured only on Train, one vector shared across all 12 configs.
    sd=xt[:,0,:5].std(axis=0); ranges=list(FEATURE_RANGES.values())
    noise=[]
    for level in [0,.25,.5,1.0]:
        for rep in range(5):
            rng=np.random.default_rng(42+rep); z=x.copy()
            z[:,:,:5]+=rng.normal(size=(len(x),1,5))*sd*level
            for i,(lo,hi) in enumerate(ranges): z[:,:,i]=np.clip(z[:,:,i],lo,hi)
            p,selected,att,order=policy(bundles['hgb'],z,y)
            first=order[:,0]; wrong=(y[np.arange(len(y)),first,0]<LIMIT)
            noise.append(dict(level_sd=level,repeat=rep,**metrics(y.reshape(-1,2),p.reshape(-1,2))['ssim'],size_mae=metrics(y.reshape(-1,2),p.reshape(-1,2))['size_bytes']['mae'],first_below_threshold=int(wrong.sum()),**summary(selected,att)))
    pd.DataFrame(noise).to_csv(OUT/'feature_noise.csv',index=False)
    # Targeted perturbation: select highest predicted SSIM inflation across +/- 1 SD per feature.
    base=predict_rows(bundles['hgb']['models'],x.reshape(-1,9)).reshape(y.shape)
    adv=[]
    for rep in range(5):
        rng=np.random.default_rng(100+rep); chosen=x.copy(); best=np.full(len(x),-np.inf)
        for k in range(20):
            z=x.copy(); z[:,:,:5]+=rng.choice([-1,1],size=(len(x),1,5))*sd
            for i,(lo,hi) in enumerate(ranges): z[:,:,i]=np.clip(z[:,:,i],lo,hi)
            p=predict_rows(bundles['hgb']['models'],z.reshape(-1,9)).reshape(y.shape)
            score=(p[...,0]-base[...,0]).max(axis=1)
            better=score>best;best[better]=score[better];chosen[better]=z[better]
        p,selected,att,order=policy(bundles['hgb'],chosen,y)
        first=order[:,0]; adv.append(dict(repeat=rep,mean_max_overprediction=float(best.mean()),first_below_threshold=int((y[np.arange(len(y)),first,0]<LIMIT).sum()),bad_accepted=int(np.sum(selected[:,0]<LIMIT)),**summary(selected,att)))
    pd.DataFrame(adv).to_csv(OUT/'adversarial.csv',index=False)
    print('Noise + adversarial done',flush=True)
    src_train=train.source_id.to_numpy()[::12]; curve=[]
    for n in [10,25,50,70]:
        for rep in range(5):
            rng=np.random.default_rng(SEED+rep); groups=rng.choice(np.unique(src_train),n,replace=False)
            keep=np.isin(src_train,groups); xx=xt[keep].reshape(-1,9); yy=yt[keep].reshape(-1,2)
            models={};t0=time.perf_counter()
            for i,target in enumerate(TARGETS):
                m=estimator('hgb',selections['hgb']['selected'][target]['parameters']);m.fit(xx,yy[:,i]);models[target]=m
            p=predict_rows(models,x.reshape(-1,9)); metr=metrics(y.reshape(-1,2),p)
            curve.append(dict(sources=n,repeat=rep,rows=len(xx),seconds=time.perf_counter()-t0,ssim_mae=metr['ssim']['mae'],size_mae=metr['size_bytes']['mae']))
            print('curve',n,rep,flush=True)
    pd.DataFrame(curve).to_csv(OUT/'learning_curve.csv',index=False)
if __name__=='__main__':
    with threadpool_limits(limits=1):main()

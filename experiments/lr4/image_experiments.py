"""Actual pixel perturbation and preview timings on DIV2K test crops."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from time import perf_counter
import hashlib, json, os
import numpy as np
import pandas as pd
from PIL import Image, features
from threadpoolctl import threadpool_limits
from ml.predict import compress_patch, load_model
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'docs/lr4/results'
CSV=ROOT/'data/processed/div2k_measurements.csv'; ZIP=ROOT/'data/raw/DIV2K_valid_HR.zip'
HGB='8c5224baf513c26b217aa5cb6645fd631eb7af8a38b0fbc479e1a24b82a75e29'
ARCHIVE='20dd31fd84d777bc1cf5d6b7654a3f569c0aec74458ae094122ad1d0489900fc'
def main():
    with ZIP.open('rb') as f: assert hashlib.file_digest(f,'sha256').hexdigest()==ARCHIVE
    bundle=load_model(ROOT/'ml/artifacts/lr3-hgb-v1.joblib',HGB)
    test=pd.read_csv(CSV).query('split == "test"').drop_duplicates('patch_id')
    preview=[]; noise=[]
    with ZipFile(ZIP) as arc:
        members={int(Path(p).stem):p for p in arc.namelist() if Path(p).suffix.lower()=='.png' and Path(p).stem.isdecimal()}
        for sid,rows in test.groupby('source_id'):
            with Image.open(BytesIO(arc.read(members[sid]))) as im: src=im.convert('RGB')
            for j,row in enumerate(rows.itertuples()):
                x,y=row.patch_x,row.patch_y;p=src.crop((x,y,x+192,y+192))
                assert hashlib.sha256(np.asarray(p).tobytes()).hexdigest()==row.pixel_sha256
                if len(preview)==0: compress_patch(bundle,p)
                t=perf_counter();r=compress_patch(bundle,p);dt=perf_counter()-t
                preview.append(dict(source_id=sid,patch_id=row.patch_id,seconds=dt,accepted=r.content is not None,attempts=r.attempts,ssim=r.actual_ssim,size_bytes=len(r.content) if r.content else None))
                if j==0:
                    a=np.asarray(p,dtype=float)
                    for level in [0,5,15,30]:
                        for rep in range(5):
                            rng=np.random.default_rng([42,sid,rep])
                            z=Image.fromarray(np.uint8(np.clip(a+rng.normal(0,level,a.shape),0,255)))
                            r=compress_patch(bundle,z)
                            noise.append(dict(source_id=sid,repeat=rep,sigma_px=level,accepted=r.content is not None,attempts=r.attempts,ssim=r.actual_ssim,predicted_ssim=r.predicted_ssim,size_bytes=len(r.content) if r.content else None))
            print('source',sid,flush=True)
    pd.DataFrame(preview).to_csv(OUT/'preview.csv',index=False)
    pd.DataFrame(noise).to_csv(OUT/'pixel_noise.csv',index=False)
    (OUT/'image_environment.json').write_text(json.dumps({'archive_sha256':ARCHIVE,'threads':1,'affinity':len(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None,'jpeg':features.version('jpg'),'webp':features.version('webp'),'avif':features.version('avif')},indent=2))
if __name__=='__main__':
    with threadpool_limits(limits=1):main()

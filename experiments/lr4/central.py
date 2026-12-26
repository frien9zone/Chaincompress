"""Small centralized control: identical bytes/metadata and storage deal in SQLite."""
import hashlib, json, sqlite3
from pathlib import Path
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
class Request(BaseModel):
    record: dict
    payload_hex: str
    rate: int=1_000_000_000
def create_app(path: Path):
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, sha TEXT, size INTEGER, data BLOB, metadata TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS deals(file_id TEXT PRIMARY KEY REFERENCES files(id), amount TEXT, status TEXT)')
    app=FastAPI(title='ChainCompress centralized baseline')
    @app.post('/storage')
    def store(req: Request):
        data=bytes.fromhex(req.payload_hex); r=req.record; h=hashlib.sha256(data).hexdigest()
        if '0x'+h!=r['compressedHash'] or len(data)!=r['sizeBytes'] or r['actualSsim']<r['minSsim']:
            raise HTTPException(422,'Hash, size or quality check failed')
        try:
            with sqlite3.connect(path) as db:
                db.execute('PRAGMA foreign_keys=ON')
                db.execute('INSERT INTO files VALUES (?,?,?,?,?)',(r['requestId'],h,len(data),data,json.dumps(r)))
                db.execute('INSERT INTO deals VALUES (?,?,?)',(r['requestId'],str(len(data)*req.rate),'Created'))
        except sqlite3.IntegrityError: raise HTTPException(409,'Duplicate')
        return {'file_id':r['requestId'],'size_bytes':len(data),'amount_wei':str(len(data)*req.rate)}
    return app

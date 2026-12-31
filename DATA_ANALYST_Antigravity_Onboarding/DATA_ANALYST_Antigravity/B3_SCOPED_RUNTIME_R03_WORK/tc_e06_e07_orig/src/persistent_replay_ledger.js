'use strict';
// Synthetic/isolated ledger primitive. DB must be provisioned explicitly by operator.
// Not a protection against an attacker with write access to DB, directory, or executable.
const {DatabaseSync}=require('node:sqlite');
const fs=require('node:fs'),path=require('node:path');
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const need=(x,r)=>{if(!x)throw Error(r);};
const META="CREATE TABLE ledger_meta (id INTEGER PRIMARY KEY CHECK(id=1), ledger_id TEXT NOT NULL, schema_version INTEGER NOT NULL CHECK(schema_version=1)) STRICT";
const USED="CREATE TABLE consumed (receipt_sha256 TEXT PRIMARY KEY NOT NULL, capture_nonce TEXT NOT NULL UNIQUE, row_snapshot_binding TEXT NOT NULL UNIQUE, consumed_at INTEGER NOT NULL CHECK(consumed_at>0)) STRICT";
const LIMIT=64*1024*1024;
function config(file,id){
  need(typeof file==='string'&&path.isAbsolute(file)&&path.resolve(file)===file&&hex(id),'REPLAY_LEDGER_CONFIG_INVALID');
}
function verifyFile(file){
  let st;try{st=fs.lstatSync(file);}catch{throw Error('REPLAY_LEDGER_MISSING');}
  need(st.isFile()&&!st.isSymbolicLink()&&st.size>0&&st.size<=LIMIT,'REPLAY_LEDGER_FILE_INVALID');
  // Reject WAL mode; DELETE journal is allowed for SQLite's transaction/crash recovery.
  need(!fs.existsSync(file+'-wal')&&!fs.existsSync(file+'-shm'),'REPLAY_LEDGER_WAL_REFUSED');
}
function setup(db){
  db.exec('PRAGMA busy_timeout=3000; PRAGMA trusted_schema=OFF; PRAGMA synchronous=FULL;');
  need(db.prepare('PRAGMA journal_mode').get().journal_mode==='delete','REPLAY_LEDGER_JOURNAL_MODE');
}
function verifySchema(db,id){
  const s=db.prepare("SELECT name,type,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name").all();
  need(s.length===2&&s[0].name==='consumed'&&s[0].type==='table'&&s[0].sql===USED&&s[1].name==='ledger_meta'&&s[1].type==='table'&&s[1].sql===META,'REPLAY_LEDGER_SCHEMA_INVALID');
  const m=db.prepare('SELECT id,ledger_id,schema_version FROM ledger_meta').all();
  need(m.length===1&&m[0].id===1&&m[0].ledger_id===id&&m[0].schema_version===1,'REPLAY_LEDGER_ID_MISMATCH');
  need(db.prepare('PRAGMA quick_check').all().every(x=>Object.values(x)[0]==='ok'),'REPLAY_LEDGER_INTEGRITY');
}
function normalize(e){const r=String(e?.message||e);return /^REPLAY_LEDGER_[A-Z_]+$/.test(r)||r==='RECEIPT_REPLAY_DETECTED'?e:Error('REPLAY_LEDGER_UNAVAILABLE');}
function initializeReplayLedger(file,id){
  config(file,id);
  // Deliberate one-time init only; the verifier never recreates a missing ledger.
  let fd;try{fd=fs.openSync(file,'wx',0o600);fs.closeSync(fd);}catch(e){throw Error(e.code==='EEXIST'?'REPLAY_LEDGER_ALREADY_EXISTS':'REPLAY_LEDGER_UNAVAILABLE');}
  let db;
  try{
    db=new DatabaseSync(file,{allowExtension:false});db.exec('PRAGMA journal_mode=DELETE;');setup(db);
    db.exec('BEGIN IMMEDIATE');db.exec(META);db.exec(USED);
    db.prepare('INSERT INTO ledger_meta VALUES (1,?,1)').run(id);
    verifySchema(db,id);db.exec('COMMIT');
  }catch(e){if(db){try{db.exec('ROLLBACK');}catch{}}throw normalize(e);}
  finally{if(db)db.close();}
  return openPersistentReplayLedger(file,id);
}
function openPersistentReplayLedger(file,id){
  config(file,id);
  function transaction(fn){
    let db;
    try{
      verifyFile(file);db=new DatabaseSync(file,{allowExtension:false});setup(db);
      // All writers share a single transaction domain. Busy/IO/corruption never allow PASS.
      db.exec('BEGIN IMMEDIATE');verifySchema(db,id);
      const result=fn(db);db.exec('COMMIT');return result;
    }catch(e){if(db){try{db.exec('ROLLBACK');}catch{}}throw normalize(e);}
    finally{if(db)db.close();}
  }
  // Validate before returning, and again on every access. Never auto-reset or prune.
  transaction(()=>null);
  return Object.freeze({
    checkAndConsume(receiptSha256,captureNonce,bindingKey,consumedAt){
      need(hex(receiptSha256)&&hex(captureNonce)&&typeof bindingKey==='string'&&/^[a-f0-9]{64}:[a-f0-9]{64}$/.test(bindingKey)&&Number.isSafeInteger(consumedAt)&&consumedAt>0,'REPLAY_LEDGER_INPUT_INVALID');
      transaction(db=>{
        const existing=db.prepare('SELECT 1 AS seen FROM consumed WHERE receipt_sha256=? OR capture_nonce=? OR row_snapshot_binding=? LIMIT 1').get(receiptSha256,captureNonce,bindingKey);
        need(!existing,'RECEIPT_REPLAY_DETECTED');
        const rows=db.prepare('INSERT INTO consumed VALUES (?,?,?,?)').run(receiptSha256,captureNonce,bindingKey,consumedAt);
        need(Number(rows.changes)===1,'REPLAY_LEDGER_WRITE_FAILED');
        const readback=db.prepare('SELECT receipt_sha256,capture_nonce,row_snapshot_binding,consumed_at FROM consumed WHERE receipt_sha256=?').get(receiptSha256);
        need(readback&&readback.receipt_sha256===receiptSha256&&readback.capture_nonce===captureNonce&&readback.row_snapshot_binding===bindingKey&&readback.consumed_at===consumedAt,'REPLAY_LEDGER_READBACK_FAILED');
      });
    },
    size(){return transaction(db=>Number(db.prepare('SELECT count(*) AS n FROM consumed').get().n));}
  });
}
module.exports={initializeReplayLedger,openPersistentReplayLedger};

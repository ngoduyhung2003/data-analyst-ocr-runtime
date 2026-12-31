'use strict';
// Local, immutable snapshot by design. External snapshot pin is mandatory.
// Not a live issuer authority verifier. No network or production mode.
const {DatabaseSync}=require('node:sqlite');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const {canonical}=require('../r02/src/registry');
const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
const exact=(o,ks)=>o&&typeof o==='object'&&!Array.isArray(o)&&Object.keys(o).sort().join(',')===ks.slice().sort().join(',');
const MAX=2000000;
const ROLES=['HISTORICAL_PROFILE','HISTORICAL_ARTICLE','HISTORICAL_REGISTRY','ARCHIVE_REFERENCE','SYNTH_DIRECTORY','SYNTH_SOURCE','DIRECTORY_OBSERVATION'];
function assert(ok,msg){if(!ok)throw Error(msg);}
function normalize(objects,records,mode){
 assert(['HISTORICAL_QUARANTINE','SYNTHETIC_OFFLINE'].includes(mode),'MODE_REFUSED');
 assert(Array.isArray(objects)&&objects.length>0&&objects.length<=1000,'OBJECT_COUNT');
 assert(Array.isArray(records)&&records.length<=1000,'RECORD_COUNT');
 const refs=new Map();
 for(const o of objects){
  assert(exact(o,['role','digest','bytes'])&&ROLES.includes(o.role)&&hex(o.digest)&&Buffer.isBuffer(o.bytes)&&o.bytes.length>0&&o.bytes.length<=MAX&&sha(o.bytes)===o.digest,'OBJECT_INVALID');
  assert(!refs.has(o.digest),'DUPLICATE_OBJECT');refs.set(o.digest,o);
  assert(mode==='SYNTHETIC_OFFLINE'?o.role.startsWith('SYNTH_'):!o.role.startsWith('SYNTH_'),'ROLE_SCOPE');
 }
 const rows=[],seen=new Set();
 for(const r of records){
  assert(exact(r,['symbol','exchange','name','issuerId','state','directoryRef','sourceRef','profileRef','captureAt'])&&/^[A-Z0-9]{3,12}$/.test(r.symbol)&&['HNX','HOSE','UPCOM'].includes(r.exchange)&&typeof r.name==='string'&&r.name.trim()===r.name&&r.name.length>0&&r.name.length<=300&&Number.isSafeInteger(r.captureAt)&&r.captureAt>=0,'RECORD_INVALID');
  assert(!seen.has(r.symbol),'DUPLICATE_SYMBOL');seen.add(r.symbol);
  assert(refs.has(r.sourceRef),'SOURCE_MISSING');
  if(mode==='HISTORICAL_QUARANTINE'){
   assert(r.state==='QUARANTINE'&&r.issuerId===null&&r.directoryRef===null&&refs.get(r.sourceRef).role==='HISTORICAL_PROFILE'&&typeof r.profileRef==='string'&&/^HNX1:[a-f0-9]{64}$/.test(r.profileRef),'HISTORY_CANNOT_PROMOTE');
  }else{
   assert(r.state==='SYNTHETIC'&&typeof r.issuerId==='string'&&r.issuerId.length>0&&r.profileRef===null&&refs.get(r.sourceRef).role==='SYNTH_SOURCE'&&refs.get(r.directoryRef)?.role==='SYNTH_DIRECTORY'&&r.sourceRef!==r.directoryRef,'SYNTH_BINDING_INVALID');
  }
  rows.push(r);
 }
 rows.sort((a,b)=>a.symbol.localeCompare(b.symbol,'en'));
 const manifest={schema:'IRX_R03_PROOF_SNAPSHOT',mode,objects:[...refs.values()].map(o=>({digest:o.digest,role:o.role,size:o.bytes.length})).sort((a,b)=>a.digest.localeCompare(b.digest)),records:rows};
 return {manifest,manifestBytes:Buffer.from(canonical(manifest)),objects:refs};
}
function createSnapshot(file,objects,records,mode){
 const p=path.resolve(file);const pack=normalize(objects,records,mode);const digest=sha(pack.manifestBytes);
 // Exclusive create. No replace; on a failed transaction no valid receipt is returned.
 const fd=fs.openSync(p,'wx',0o600);fs.closeSync(fd);
 let db;
 try{
  db=new DatabaseSync(p);
  db.exec('PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; PRAGMA trusted_schema=OFF; BEGIN IMMEDIATE; CREATE TABLE manifest (id INTEGER PRIMARY KEY CHECK(id=1), bytes BLOB NOT NULL); CREATE TABLE objects (digest TEXT PRIMARY KEY, role TEXT NOT NULL, bytes BLOB NOT NULL);');
  db.prepare('INSERT INTO manifest VALUES (1,?)').run(pack.manifestBytes);
  const ins=db.prepare('INSERT INTO objects VALUES (?,?,?)');
  for(const o of pack.objects.values())ins.run(o.digest,o.role,o.bytes);
  db.exec('COMMIT');db.close();db=null;
  const read=readSnapshot(p,digest);
  assert(read.manifest.mode===mode,'POST_READBACK_MODE');
  return {snapshotSha256:digest,fileSha256:sha(fs.readFileSync(p)),size:fs.statSync(p).size,objects:read.manifest.objects.length,records:read.manifest.records.length,mode};
 }catch(e){if(db){try{db.exec('ROLLBACK');}catch{}db.close();}throw e;}
}
function readSnapshot(file,expectedDigest){
 assert(hex(expectedDigest),'EXTERNAL_PIN_REQUIRED');
 const p=path.resolve(file),st=fs.lstatSync(p);
 assert(st.isFile()&&!st.isSymbolicLink()&&st.size>0&&st.size<=64*1024*1024,'DB_FILE_INVALID');
 // Journals or sidecars mean unexpected writer/recovery state. No repair or retry.
 for(const s of ['-journal','-wal','-shm'])assert(!fs.existsSync(p+s),'DB_NOT_QUIESCENT');
 const db=new DatabaseSync(p,{readOnly:true,timeout:1000,allowExtension:false});
 try{
  db.exec('PRAGMA query_only=ON; PRAGMA trusted_schema=OFF; BEGIN');
  assert(db.prepare('PRAGMA quick_check').all().every(x=>Object.values(x)[0]==='ok'),'DB_INTEGRITY');
  const schema=db.prepare("SELECT name,type FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name").all();
  assert(schema.length===2&&schema[0].name==='manifest'&&schema[1].name==='objects'&&schema.every(x=>x.type==='table'),'UNEXPECTED_SCHEMA');
  const mr=db.prepare('SELECT id,bytes FROM manifest').all();
  assert(mr.length===1&&mr[0].id===1,'MANIFEST_COUNT');
  const mb=Buffer.from(mr[0].bytes);assert(sha(mb)===expectedDigest,'SNAPSHOT_PIN_MISMATCH');
  const m=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(mb));assert(canonical(m)===mb.toString('utf8')&&exact(m,['schema','mode','objects','records'])&&m.schema==='IRX_R03_PROOF_SNAPSHOT','MANIFEST_FORMAT');
  const raw=db.prepare('SELECT digest,role,bytes FROM objects').all().map(x=>({digest:x.digest,role:x.role,bytes:Buffer.from(x.bytes)}));
  const built=normalize(raw,m.records,m.mode);assert(built.manifestBytes.equals(mb),'OBJECT_SET_OR_MANIFEST_MISMATCH');
  db.exec('COMMIT');
  return {manifest:m,objects:built.objects};
 }finally{db.close();}
}
module.exports={createSnapshot,readSnapshot,sha};

'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {spawn}=require('node:child_process');
const {DatabaseSync}=require('node:sqlite');
const {initializeReplayLedger:init,openPersistentReplayLedger:open}=require('../src/persistent_replay_ledger');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'tc-replay-ledger-'));
const id='f'.repeat(64), other='e'.repeat(64), t=1_800_000_000_000;
const h=(i)=>i.toString(16).padStart(64,'0');
const triple=(i)=>[h(i),h(i+100),h(i+200)+':'+h(i+300),t];
const db=(s)=>path.join(dir,s+'.db');
const mod=path.resolve(__dirname,'../src/persistent_replay_ledger.js');
function proc(code,args){
  return new Promise((resolve,reject)=>{
    const child=spawn(process.execPath,['-e',code,...args],{stdio:['ignore','pipe','pipe']});
    let out='',err='';
    child.stdout.on('data',x=>out+=x);child.stderr.on('data',x=>err+=x);
    child.on('error',reject);
    child.on('close',(status,signal)=>resolve({status,signal,out:out.trim(),err}));
  });
}
const consumer=`const {openPersistentReplayLedger:open}=require(process.argv[1]);try{const l=open(process.argv[2],process.argv[3]);const x=JSON.parse(process.argv[4]);l.checkAndConsume(...x);console.log('ACCEPTED')}catch(e){console.log(e.message)}`;
let pass=0,fail=0;
async function test(name,fn){
  try{await fn();console.log('PASS '+name);pass++}catch(e){console.error('FAIL '+name+' '+e.stack);fail++}
}
(async()=>{
  try{
    await test('one-time explicit initialization; missing file not created; duplicate init rejected',()=>{
      const p=db('init');assert.throws(()=>open(p,id),/REPLAY_LEDGER_MISSING/);assert.equal(fs.existsSync(p),false);
      const l=init(p,id);assert.equal(l.size(),0);assert.throws(()=>init(p,id),/REPLAY_LEDGER_ALREADY_EXISTS/);
      assert.throws(()=>open(p,other),/REPLAY_LEDGER_ID_MISMATCH/);
    });
    await test('receipt survives fresh handle and duplicate does not partially consume nonce',()=>{
      const p=db('restart');init(p,id).checkAndConsume(...triple(1));const fresh=open(p,id);
      assert.throws(()=>fresh.checkAndConsume(triple(1)[0],...triple(2).slice(1)),/RECEIPT_REPLAY_DETECTED/);
      fresh.checkAndConsume(...triple(2));assert.equal(open(p,id).size(),2);
    });
    await test('nonce and row/snapshot binding each independently unique',()=>{
      const l=init(db('uniques'),id);l.checkAndConsume(...triple(1));
      const [r,n,b]=triple(2),[,n1,b1]=triple(1);
      assert.throws(()=>l.checkAndConsume(r,n1,b,t),/RECEIPT_REPLAY_DETECTED/);
      assert.throws(()=>l.checkAndConsume(r,n,b1,t),/RECEIPT_REPLAY_DETECTED/);
      l.checkAndConsume(r,n,b,t);assert.equal(l.size(),2);
    });
    await test('malformed tokens, unsafe timestamp and ledger identity fail closed',()=>{
      const l=init(db('invalid'),id);assert.throws(()=>l.checkAndConsume('bad',...triple(1).slice(1)),/REPLAY_LEDGER_INPUT_INVALID/);
      assert.throws(()=>l.checkAndConsume(...triple(1).slice(0,3),NaN),/REPLAY_LEDGER_INPUT_INVALID/);
      assert.throws(()=>open(db('invalid'),'bad'),/REPLAY_LEDGER_CONFIG_INVALID/);assert.equal(l.size(),0);
    });
    await test('WAL sidecar, corrupt file, and extra schema rejected',()=>{
      const p=db('schema');const l=init(p,id);fs.writeFileSync(p+'-wal','unexpected');
      assert.throws(()=>l.checkAndConsume(...triple(1)),/REPLAY_LEDGER_WAL_REFUSED/);fs.unlinkSync(p+'-wal');
      let raw=new DatabaseSync(p);raw.exec('CREATE TABLE unauthorized(x)');raw.close();
      assert.throws(()=>open(p,id),/REPLAY_LEDGER_SCHEMA_INVALID/);
      fs.writeFileSync(db('corrupt'),'not sqlite');assert.throws(()=>open(db('corrupt'),id),/REPLAY_LEDGER_/);
    });
    await test('six independent processes contend for same receipt: exactly one commit',async()=>{
      const p=db('race');init(p,id);
      const res=await Promise.all(Array.from({length:6},()=>proc(consumer,[mod,p,id,JSON.stringify(triple(1))])));
      assert.ok(res.every(x=>x.status===0));assert.equal(res.filter(x=>x.out==='ACCEPTED').length,1);
      assert.equal(res.filter(x=>x.out==='RECEIPT_REPLAY_DETECTED').length,5);
      assert.equal(open(p,id).size(),1);console.log('  EVIDENCE accepted=1 replay_denied=5 stored=1');
    });
    await test('four independent processes with distinct receipts all commit',async()=>{
      const p=db('distinct');init(p,id);
      const res=await Promise.all(Array.from({length:4},(_,i)=>proc(consumer,[mod,p,id,JSON.stringify(triple(i+1))])));
      assert.ok(res.every(x=>x.status===0&&x.out==='ACCEPTED'));assert.equal(open(p,id).size(),4);
      console.log('  EVIDENCE accepted=4 stored=4');
    });
    await test('abrupt process death before commit rolls back uncommitted row',async()=>{
      const p=db('crash');init(p,id);
      const code=`const {DatabaseSync}=require('node:sqlite');const d=new DatabaseSync(process.argv[1]);d.exec('PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; BEGIN IMMEDIATE');d.prepare('INSERT INTO consumed VALUES (?,?,?,?)').run(...JSON.parse(process.argv[2]));process.kill(process.pid,'SIGKILL')`;
      const result=await proc(code,[p,JSON.stringify(triple(1))]);assert.equal(result.signal,'SIGKILL');
      const l=open(p,id);assert.equal(l.size(),0);l.checkAndConsume(...triple(1));assert.equal(l.size(),1);
      console.log('  EVIDENCE SIGKILL, precommit_rows=0 subsequent_commit=1');
    });
  }finally{fs.rmSync(dir,{recursive:true,force:true});}
  console.log('TOTAL '+pass+'/'+(pass+fail));if(fail)process.exitCode=1;
})().catch(e=>{console.error(e);process.exitCode=1});

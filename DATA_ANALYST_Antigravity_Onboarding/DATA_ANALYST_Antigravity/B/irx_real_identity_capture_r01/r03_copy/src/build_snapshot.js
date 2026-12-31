'use strict';
const fs=require('node:fs'),path=require('node:path');
const {createSnapshot}=require('./proof_store');
const dir=process.argv[2],out=process.argv[3];
const input=JSON.parse(fs.readFileSync(path.join(dir,'import.json'),'utf8'));
if(input.mode!=='HISTORICAL_QUARANTINE')throw Error('HISTORY_ONLY');
const result=createSnapshot(out,input.objects.map(o=>({...o,bytes:fs.readFileSync(path.join(dir,o.digest))})),input.records,input.mode);
console.log(JSON.stringify(result,null,2));

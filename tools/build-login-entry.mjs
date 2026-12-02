import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import {build} from 'esbuild';

const root=path.resolve(import.meta.dirname,'..');
const target=path.resolve(process.argv[2]||path.join(root,'deployment/ux-workspaces-20261106/portal-release/login'));
const entry=path.join(root,'web/login/entry-copy.js');
const result=await build({entryPoints:[entry],bundle:true,write:false,format:'esm',platform:'browser',target:'es2022',minify:true,legalComments:'none'});
if(result.outputFiles.length!==1)throw new Error('Expected one login entry bundle');
const bytes=Buffer.from(result.outputFiles[0].contents);
const digest=crypto.createHash('sha256').update(bytes).digest('hex').slice(0,12);
const name=`entry-copy-${digest}.js`;
const asset=path.join(target,name);
const index=path.join(target,'index.html');
const html=fs.readFileSync(index,'utf8');
const current=[...html.matchAll(/\/login\/assets\/(entry-copy-[0-9a-f]{12}\.js)/g)].map(match=>match[1]);
if(current.length!==1)throw new Error(`Expected one current entry-copy reference: ${current}`);
if(fs.existsSync(asset)&&!fs.readFileSync(asset).equals(bytes))throw new Error('Fingerprint collision');
if(!fs.existsSync(asset)){
 const pending=path.join(target,`.${name}.${process.pid}.pending`);
 try{
  fs.writeFileSync(pending,bytes,{mode:0o644});
  fs.renameSync(pending,asset);
 }finally{fs.rmSync(pending,{force:true});}
}
if(current[0]!==name){
 const backup=path.join(target,'index.html.before-login-entry');
 if(!fs.existsSync(backup))fs.copyFileSync(index,backup);
 const pending=path.join(target,`.index.${process.pid}.pending`);
 try{
  fs.writeFileSync(pending,html.replace(`/login/assets/${current[0]}`,`/login/assets/${name}`),{mode:0o644});
  fs.renameSync(pending,index);
 }finally{fs.rmSync(pending,{force:true});}
}
console.log(JSON.stringify({asset,previous:current[0],entry:name,sha256:crypto.createHash('sha256').update(bytes).digest('hex'),bytes:bytes.length,staged:false},null,2));

// DOM property assignment and existing catalog handlers only, no real downloads.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {dom} from './dom_fixture.mjs';

test('catalog thumbnails set lazy/async before src while selected models and load handlers remain unchanged',()=>{
  const {document}=dom('<h2 class="agent-heading"></h2><span id="model-catalog-count"></span><div id="model-cards" hidden></div><select id="compare-robot"><option value="panda">Panda</option></select><select id="rsi-protocol-robot"><option value="missing">Missing</option></select><img id="sim-frame" src="/api/stream"><img id="camera-front" src="/api/agent/observation/front.jpg">');
  const assigned=[],commands=[],create=document.createElement.bind(document);
  document.createElement=name=>{
    const node=create(name);
    if(name==='img')Object.defineProperty(node,'src',{get(){return this.getAttribute('src');},set(value){assigned.push({url:value,loading:this.loading,decoding:this.decoding});this.setAttribute('src',value);}});
    return node;
  };
  const frames=['sim-frame','camera-front'].map(id=>[document.getElementById(id),document.getElementById(id).outerHTML]);
  const scope={document,Option:function(label,value){const n=create('option');n.textContent=label;n.value=value;return n;},callbacks:{operate:value=>commands.push(value)}};
  const source=fs.readFileSync(new URL('../src/multiarm.js',import.meta.url),'utf8').replace(/^export /gm,'');
  vm.runInNewContext(source+'\ninitMultiarm(callbacks);',scope);
  scope.models=[{id:'panda',name:'Panda',image:'/models/panda.png',arm_dof:7,hand_dof:2},{id:'dual',name:'双臂',image:'/models/dual.png',robot_count:2},{id:'text',name:'文字环境'}];
  const unchanged=JSON.stringify(scope.models);
  vm.runInNewContext('updateModelCatalog(models,"panda")',scope);
  assert.equal(assigned.length,2);
  assert.deepEqual(assigned.map(x=>[x.loading,x.decoding]),[['lazy','async'],['lazy','async']],'properties already set when src receives its URL');
  const buttons=[...document.querySelectorAll('.model-card')];
  assert.equal(buttons[0].getAttribute('aria-pressed'),'true');assert.ok(buttons[0].classList.contains('selected'));
  assert.equal(buttons[1].getAttribute('aria-pressed'),'false');assert.equal(buttons[1].querySelector('img').alt,'双臂');
  assert.equal(buttons[2].querySelector('img'),null);assert.equal(document.querySelector('#compare-robot').value,'panda');assert.equal(document.querySelector('#rsi-protocol-robot').value,'panda');
  assert.equal(commands.length,0);buttons[1].click();assert.equal(JSON.stringify(commands),JSON.stringify([{action:'load',model:'dual'}]));
  assert.equal(JSON.stringify(scope.models),unchanged);
  for(const [node,html] of frames){assert.equal(node.outerHTML,html);assert.equal(document.getElementById(node.id),node);}
});

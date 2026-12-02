import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import {parseHTML} from 'linkedom';

function fixture(){
  const {document,window}=parseHTML('<html><body><label>任务<select id="task-select"></select></label></body></html>');
  const source=readFileSync(new URL('../src/task_library.js',import.meta.url),'utf8').replace(/^import .*;\s*$/gm,'').replace(/export function/g,'function');
  const scope=vm.createContext({document});vm.runInContext(source+'\nglobalThis.api={taskChoices,renderTaskChoices,renderTaskGuide}',scope);
  const catalog={scenes:[{id:'kitchen',tasks:['A','B','C'],recommended_tasks:['A','B']}],tasks:{A:{name:'清洗',guide:{category:'烹饪',outline:['开水','清洗']}},B:{name:'收纳',guide:{category:'整理',outline:['取物','归位']}},C:{name:'当前实验'}}};
  return {document,window,api:scope.api,catalog,select:document.querySelector('select')};
}

test('featured filter retains a currently loaded task outside recommendations',()=>{
  const {api,catalog}=fixture();assert.deepEqual(Array.from(api.taskChoices(catalog,'kitchen','C'),x=>x.id),['C','A','B']);
  assert.deepEqual(Array.from(api.taskChoices(catalog,'kitchen',null,false),x=>x.id),['A','B','C']);
});
test('locked selection cannot be changed by the task-range buttons',()=>{
  const {api,catalog,select,document,window}=fixture();let changes=0;
  api.renderTaskChoices(catalog,'kitchen',select,'A',()=>changes++);select.disabled=true;
  document.querySelectorAll('#task-library-filter button')[1].dispatchEvent(new window.Event('click'));
  assert.equal(changes,0);assert.equal(document.querySelectorAll('option').length,2);
});
test('task guide is plain text and never presents a fabricated completion status',()=>{
  const {api,document}=fixture();api.renderTaskGuide({guide:{category:'厨房',outline:['<img src=x>','关门']}},false);
  assert.equal(document.querySelector('#task-library-guide img'),null);
  assert.ok(document.querySelector('#task-library-guide').textContent.includes('<img src=x>'));
  api.renderTaskGuide(null,false);assert.equal(document.querySelector('#task-library-guide').hidden,true);
});

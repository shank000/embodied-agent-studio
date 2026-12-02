import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {dom} from './dom_fixture.mjs';
import {createAutonomyToolEditor} from '../src/autonomy_ui.js';

function setup(){
  const html=readFileSync(new URL('../index.html',import.meta.url),'utf8');
  const {document,Event}=dom(html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)[1]);
  const root=document.getElementById('config-autonomy-tools'),add=document.getElementById('add-autonomy-tool');
  const editor=createAutonomyToolEditor(root,add,document),field=key=>root.querySelector(`[name=autonomy-tool-${key}]`);
  return{document,Event,root,add,editor,field};
}
const saved={name:'vision',kind:'perception',model:'vision-model',description:'定位目标物体',endpoint:'https://tools.example/predict',timeout_s:120,has_api_key:true};

test('grouped tool fields preserve configuration and saved-key identity through editing and disabled reloads',()=>{
  const {document,Event,root,editor,field,add}=setup();editor.load([saved]);
  assert.equal(field('description').tagName,'TEXTAREA');assert.equal(field('description').value,saved.description);
  assert.equal(editor.read()[0].timeout_s,120);assert.equal(editor.read()[0].api_key,'');assert.match(field('api_key').placeholder,/留空保留/);
  field('endpoint').value='https://new.example/predict';field('endpoint').dispatchEvent(new Event('input'));
  assert.doesNotMatch(field('api_key').placeholder,/留空保留/);assert.match(root.querySelector('#'+field('api_key').getAttribute('aria-describedby')).textContent,/重新填写/);
  field('timeout_s').dispatchEvent(new Event('invalid'));assert.equal(root.querySelector('details').open,true);
  editor.setDisabled(true);editor.load([saved]);assert.equal(field('timeout_s').disabled,true);assert.equal(field('description').disabled,true);assert.equal(add.disabled,true);
  editor.setDisabled(false);assert.equal(field('description').disabled,false);assert.equal(editor.read()[0].timeout_s,120);
  assert.equal(document.getElementById('autonomy-tools-count').textContent,'1 / 8');
});

test('tool counts, the limit and the empty state remain correct when adding and removing drafts',()=>{
  const {document,root,editor,add}=setup();editor.load();assert.equal(root.querySelector('.autonomy-tools-empty').hidden,false);
  for(let i=0;i<9;i++)add.click();assert.equal(root.querySelectorAll('.autonomy-tool').length,8);assert.equal(add.disabled,true);
  root.querySelector('.autonomy-tool-remove').click();assert.equal(add.disabled,false);assert.equal(document.getElementById('autonomy-tools-count').textContent,'7 / 8');
  for(const button of [...root.querySelectorAll('.autonomy-tool-remove')])button.click();assert.equal(editor.read().length,0);
  assert.equal(root.querySelector('.autonomy-tools-empty').hidden,false);assert.equal(document.getElementById('autonomy-tools-save-note').hidden,false,'removing the last tool still explains save behavior');
});

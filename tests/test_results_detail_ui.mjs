// Pure source/DOM and CSS budgets. No browser, service, model, or simulation.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import postcss from 'postcss';
import {dom} from './dom_fixture.mjs';
import {costSourceMarkup,renderExperimentCosts} from '../src/experiment_costs.js';

const html=readFileSync('index.html','utf8');
const css=postcss.parse(readFileSync('src/results_detail.css','utf8'));
const research=readFileSync('src/research.js','utf8').replace(/^import .*;\s*$/gm,'').replace(/^export\s*\{[^}]*\}\s*from\s*[^;]+;\s*$/gm,'').replace(/\bexport /g,'');
function fixture(){
  const {document}=dom(html);
  const scope=vm.createContext({document,URLSearchParams,console});
  vm.runInContext(research,scope);
  return {document,run:code=>vm.runInContext(code,scope),scope};
}
function rendered(cost){const f=fixture();f.scope.cost=cost;f.run('renderResultCost(cost)');return f;}
const partial={status:'partial',basis:'current_price_estimate',billable_calls:2,total_calls:3,priced_calls:1,missing_calls:2,
  amount_usd:null,known_amount_usd:.02,call_count_incomplete:true,
  warnings:['Provider usage absent; cancelled response <private>'],
  breakdown:[{component:'input',tokens:null,rate_per_million:null,amount_usd:null}],
  price_sources:[{provider:'fixture',model:'very-long-model-'.repeat(16),source_url:'https://example.org/price',updated_at:'2026-01-01'}]};

test('unknown/partial amounts, unreadable calls, current-price caveat and exact warnings remain outside disclosure',()=>{
  const {document}=rendered(partial);
  for(const id of ['result-cost-amounts','result-cost-note','result-cost-warnings']){
    const node=document.getElementById(id);assert.equal(node.closest('details'),null);assert.equal(node.hidden,false);
  }
  assert.match(document.querySelector('#result-cost-amounts').textContent,/0.02.*已知部分/);
  const note=document.querySelector('#result-cost-note').textContent;
  assert.match(note,/调用总数不完整.*无法读取/);
  assert.match(note,/不代表实验当时的价格/);
  assert.match(note,/取消前未返回的 usage 不会按 0 补算/);
  assert.equal(document.querySelector('#result-cost-warnings li').textContent,partial.warnings[0]);
  assert.equal(document.querySelector('#result-cost-warnings private'),null);
});

test('long provenance uses existing disclosure; refresh and original error region remain reachable',()=>{
  const {document}=rendered(partial);
  const source=document.querySelector('#result-price-snapshots');
  assert.equal(source.closest('details').querySelector('summary').textContent,'费用组成与本次计价来源');
  assert.match(source.textContent,/API 调用 2 次/);
  assert.match(source.textContent,/实际账单以服务商为准/);
  assert.ok(source.textContent.includes(partial.price_sources[0].model));
  assert.equal(source.querySelector('a').href,'https://example.org/price');
  assert.equal(document.querySelector('#refresh-pricing').closest('details'),null);
  assert.equal(document.querySelector('#pricing-error').closest('details'),null);
  assert.equal(source.closest('details').hasAttribute('open'),false);
});

test('each wrapped fee field keeps its original table header, unknown data and accessible roles',()=>{
  const {document}=rendered(partial),table=document.querySelector('.cost-breakdown-table');
  const headers=[...table.querySelectorAll('th')].map(n=>n.textContent);
  const cells=[...table.querySelectorAll('td')];
  assert.equal(table.getAttribute('role'),'table');assert.equal(cells.length,4);
  cells.forEach((cell,i)=>{
    assert.equal(cell.getAttribute('role'),'cell');
    assert.equal(cell.querySelector('.cost-cell-label').textContent,headers[i]);
    assert.equal(cell.querySelector('.cost-cell-label').getAttribute('aria-hidden'),'true');
  });
  assert.match(cells[3].textContent,/不可估算/);assert.doesNotMatch(table.textContent,/USD 0\.00/);
});

test('long model names are complete text, and source call/cost values survive responsive labels',()=>{
  const model='namespace/model-with-no-breaks_'.repeat(18);
  const {document}=dom('<table><tbody>'+costSourceMarkup({phase:'agent',provider:'fixture',model,calls:2,failed_calls:1,
    known_input_tokens:0,known_output_tokens:null,known_input_tokens_calls:1,known_output_tokens_calls:0,
    cost:{amount_usd:null,known_amount_usd:0,known_amount_available:true,missing_calls:1}})+'</tbody></table>');
  const cells=[...document.querySelectorAll('td')];
  assert.equal(cells.length,4);assert.ok(cells[0].textContent.includes(model));
  assert.match(cells[1].textContent,/失败 \/ 取消 1 次/);
  assert.match(cells[2].textContent,/输入 已知 0 \/ 输出 未返回/);
  assert.match(cells[3].textContent,/已知部分 \$0.000000（未完整估算）/);
  assert.equal(document.querySelectorAll('[title]').length,0,'full data is not relegated to tooltip');
});

test('expense form, export paths, totals and unmetered warnings remain intact on repeated renders',()=>{
  const {document}=dom('<section id="expenses"></section>');const root=document.querySelector('#expenses');
  const a={run_id:'run A',cost_attribution:{known_total_usd:0,known_total_available:false,non_model_amount_usd:0,non_model_amount_available:false,
    sources:[],note:'Known values only; missing charges are not zero.',warnings:['Unit price not returned'],coverage_details:{calls:1,missing_price_or_usage_calls:1}}};
  renderExperimentCosts(root,a);
  const form=root.querySelector('form'),handler=form.onsubmit;
  assert.deepEqual([...form.querySelectorAll('[name]')].map(n=>n.name),['category','name','quantity','unit','unit_price_usd','source','evidence_type','source_invoice_id','allocation_key','allocation_rule','note']);
  assert.equal(typeof handler,'function');assert.equal(typeof root._voidExpense,'function');
  assert.match(root.querySelector('.expense-total').textContent,/未完整估算.*未登记/);
  assert.equal(root.querySelector('.expense-note').textContent,a.cost_attribution.note);
  const warnings=root.querySelector('.expense-coverage');assert.equal(warnings.closest('details'),null);assert.match(warnings.textContent,/Unit price not returned/);
  const links=[...root.querySelectorAll('a')].map(n=>n.getAttribute('href'));
  assert.deepEqual(links,['/api/runs/run%20A/training','/api/runs/run%20A/bundle']);
  renderExperimentCosts(root,a);assert.equal(root.querySelector('form'),form);assert.equal(form.onsubmit,handler);
});

test('sticky master list is desktop-only, contained and excludes explicit layout/height choices',()=>{
  const media=css.nodes.find(n=>n.type==='atrule'&&n.name==='media');
  assert.equal(media.params,'(min-width: 761px)');const rule=media.nodes.find(n=>n.type==='rule');
  for(const fragment of [':not(.layout-editing)',':not(.layout-custom-columns)',':not(.layout-fixed-height)'])assert.ok(rule.selector.includes(fragment));
  const props=Object.fromEntries(rule.nodes.filter(n=>n.type==='decl').map(n=>[n.prop,n.value]));
  assert.equal(props.position,'sticky');assert.equal(props.top,'8px');assert.equal(props.overflow,'auto');
  assert.match(props['max-height'],/100dvh/);assert.equal(props['align-self'],'start');
  assert.ok(!css.toString().includes('!important'));
});

test('responsive grouping follows detail-column width and leaves long values untruncated',()=>{
  const widths=css.nodes.filter(n=>n.type==='atrule'&&n.name==='container').map(n=>n.params);
  assert.deepEqual(widths,['result-detail (max-width: 840px)','result-detail (max-width: 420px)']);
  const forbidden=[];css.walkDecls(d=>{if(['text-overflow','line-clamp','-webkit-line-clamp'].includes(d.prop)||d.value==='ellipsis')forbidden.push(d.toString());});
  assert.deepEqual(forbidden,[]);
  assert.match(css.toString(),/table-layout: fixed; white-space: normal/);
  assert.match(css.toString(),/overflow-wrap: anywhere/);
  assert.match(css.toString(),/repeat\(2, minmax\(0, 1fr\)\)/);
  assert.match(css.toString(),/td\[colspan\].*grid-column: 1 \/ -1/);
});

// Arithmetic from current shell and results defaults, not browser geometry.
for(const [width,height] of [[1072,1244],[1440,1000],[1280,720]])test(`result CSS budget ${width}x${height}`,()=>{
  const rail=width<=1250?130:152,mainPadding=32,master=width<=1100?275:310,gap=16,panelPadding=width<=1100?36:48;
  const detail=width-rail-mainPadding-master-gap-panelPadding-4;
  assert.ok(detail>=500,`${detail}px detail column`);
  const groupedThreshold=Number(css.nodes.find(n=>n.type==='atrule'&&n.name==='container').params.match(/(\d+)px/)[1]);
  const fields=detail<=groupedThreshold?2:4,fieldWidth=fields===2?(detail-16)/2:detail/4-20;
  assert.ok(fieldWidth>=190,'readable field width; long values wrap');
  assert.ok(height-56-140>=500,'master list viewport budget');
});

test('result-only CSS uses inherited type/Radix/hairlines, no motion or unrelated selectors',()=>{
  const videoSelector=/^\.run-video-(?:panel(?:[. >]|$)|feedback$|unavailable$)/;
  css.walkRules(r=>assert.ok(r.selector.includes('#logs-view')||r.selector.split(/,\s*/).every(selector=>videoSelector.test(selector)),r.selector));
  css.walkDecls(d=>{
    assert.doesNotMatch(d.value,/#(?:[\da-f]{3}){1,2}\b|\brgba?\(/i);
    if(d.prop==='font-size')assert.ok(['var(--font-body)','var(--font-meta)'].includes(d.value));
    if(d.prop.startsWith('border')&&d.value!=='0'){
      if(d.parent.selector.startsWith('.run-video-panel')){
        if(d.prop==='border')assert.match(d.value,/^1px solid var\(--slate-6\)$/);
        else if(d.prop==='border-color')assert.match(d.value,/^var\(--indigo-7\)$/);
        else{assert.equal(d.prop,'border-radius');assert.equal(d.value,'7px');}
      }else assert.match(d.value,/^0\.5px /);
    }
    assert.ok(!['animation','transition','box-shadow','filter','transform'].includes(d.prop));
  });
});

import {workspaceFetch} from './connection_state.js';
import {createSectionTabs} from './section_tabs.js';
import {renderExecutionTrace} from './execution_trace.js';
import {callCard, count, duration, escapeText, list, roundContent, roundState, toolTitle} from './attempt_evidence.js';

const views = new WeakMap();
const PAGE_SIZE = 7;
const FILTERS = [
  ['all','全部',() => true],
  ['model','模型请求',row => row.model_count > 0 || row.has_model_output],
  ['tool','工具调用',row => row.tool_count > 0 || row.tools.length > 0],
  ['issue','需关注',row => row.issue],
];

function legacyTools(row) {
  const result = [];
  for (const event of list(row.events)) {
    const name = event.data?.name;
    if (event.event === 'tool_call') {
      result.push({key:`tool:${row.round}:${result.length+1}`,name,request:event});
    } else if (event.event === 'tool_result' || event.event === 'tool_error') {
      const pending = result.filter(tool => tool.name === name && tool.request && !tool.receipt);
      if (pending.length === 1) pending[0].receipt = event;
      else result.push({key:`tool:${row.round}:${result.length+1}`,name,receipt:event});
    }
  }
  return result;
}

async function legacyInspection(runId, query, signal) {
  const fetchPage = async offset => {
    const response = await workspaceFetch(`/api/runs/${runId}/rounds?limit=1&offset=${offset}`,{signal,cache:'no-store'});
    if (!response.ok) throw Error('无法读取此子任务的记录。');
    return response.json();
  };
  const initial = await fetchPage(0);
  if (query.view !== 'round') return initial;
  const numbers = list(initial.round_numbers).length ? initial.round_numbers : list(initial.rounds).map(row => row.round);
  const index = numbers.map(round => ({round,models:[],tools:[],model_count:0,tool_count:0,issue:false}));
  const byNumber = new Map(index.map(row => [row.round,row]));
  for (const span of list(initial.execution_trace?.spans)) {
    const row = byNumber.get(span.round);
    if (!row) continue;
    row.issue ||= ['error','failed','interrupted'].includes(span.status);
    if (span.lane === 'model') {
      row.model_count++;
      if (span.model && !row.models.includes(span.model)) row.models.push(span.model);
    }
    if (span.lane === 'tool') {
      row.tool_count++;
      if (span.label && !row.tools.includes(span.label)) row.tools.push(span.label);
    }
  }
  const target = query.round ?? (initial.active ? numbers[0] : index.find(row => row.model_count)?.round ?? numbers[0]);
  const offset = numbers.indexOf(target);
  const page = offset > 0 ? await fetchPage(offset) : initial;
  const row = offset < 0 ? null : page.rounds?.[0];
  if (row) {
    row.tools = legacyTools(row);
    const overview = byNumber.get(row.round);
    if (overview) Object.assign(overview,{
      status:row.status, elapsed_s:row.elapsed_s, model_count:list(row.calls).length,
      tool_count:row.tools.filter(tool => tool.request).length,
      models:[...new Set(list(row.calls).map(call => call.model).filter(Boolean))],
      tools:[...new Set(row.tools.map(tool => tool.name).filter(Boolean))],
      has_model_output:list(row.events).some(event => event.event === 'model_output'),
    });
  }
  return {...initial,round:row,index,preparation_count:list(initial.preparation_calls).length,session_count:list(initial.session_calls).length};
}

async function fetchInspection(id, query, signal) {
  const runId = encodeURIComponent(id);
  const params = new URLSearchParams({view:query.view});
  if (query.round != null) params.set('round',query.round);
  if (query.index) params.set('index','true');
  const response = await workspaceFetch(`/api/lab/runs/${runId}/interactions?${params}`,{signal,cache:'no-store'});
  if (response.status === 404) return legacyInspection(runId,query,signal);
  if (!response.ok) throw Error('读取执行记录失败，请重试。');
  return response.json();
}

function setText(node,text) {
  if (node.textContent !== text) node.textContent = text;
}

function reveal(node) {
  if (!node) return;
  node.focus?.({preventScroll:true});
  node.scrollIntoView?.({block:'nearest',inline:'nearest'});
}

function retainDisclosures(host, html) {
  const scroller = host.closest('.monitor-inspector-body');
  const position = scroller?.scrollTop;
  const open = new Set([...host.querySelectorAll('details[data-disclosure][open]')].map(node => node.dataset.disclosure));
  host.innerHTML = html;
  for (const folded of host.querySelectorAll('details[data-disclosure]')) {
    if (open.has(folded.dataset.disclosure)) folded.open = true;
  }
  if (scroller) scroller.scrollTop = position;
}

export function createAttemptInspector(host, id, {request=fetchInspection}={}) {
  const doc = host.ownerDocument;
  const tabs = createSectionTabs(host,'attempt-inspection',[
    ['round','逐轮记录'],['trace','执行时间线'],['session','准备与会话'],
  ]);
  const roundPane = tabs.panels.get('round');
  const tracePane = tabs.panels.get('trace');
  const sessionPane = tabs.panels.get('session');
  tabs.nav.setAttribute('aria-label','子任务详情视图');
  const toolbar = doc.createElement('div');
  toolbar.className = 'attempt-inspection-toolbar';
  const refresh = doc.createElement('button');
  refresh.type = 'button';
  refresh.textContent = '刷新记录';
  refresh.addEventListener('click',() => load({force:true}));
  tabs.nav.before(toolbar);
  toolbar.append(tabs.nav,refresh);
  tabs.buttons.get('session').hidden = true;
  host.classList.add('attempt-inspection');
  const initialNote = doc.createElement('div');
  initialNote.className = 'attempt-read-status';
  initialNote.setAttribute('role','status');
  initialNote.innerHTML = '<span></span><button type="button" hidden>重试</button>';
  host.prepend(initialNote);
  roundPane.innerHTML = `<div class="attempt-split" data-mobile-pane="round">
    <aside class="attempt-round-index" aria-label="轮次导航">
      <header><div><strong>轮次</strong><p data-index-total>读取记录…</p></div>
        <button type="button" class="attempt-mobile-button" data-round-control="close-list">返回详情</button></header>
      <form class="attempt-jump"><input type="number" min="1" step="1" inputmode="numeric" placeholder="轮次号" aria-label="跳转轮次号" required>
        <button type="submit">跳转</button><span role="status" hidden></span></form>
      <div class="attempt-filters" role="group" aria-label="按内容筛选轮次"></div>
      <ol class="attempt-round-list"></ol>
      <p data-empty-index hidden class="attempt-muted">没有匹配的轮次</p>
      <footer class="attempt-paging"><button type="button" aria-label="较新一页" data-round-control="newer">‹</button><span></span>
        <button type="button" aria-label="较早一页" data-round-control="older">›</button></footer>
    </aside>
    <section class="attempt-selected" aria-label="选中轮次">
      <div class="attempt-selected-toolbar">
        <button type="button" class="attempt-mobile-button" data-round-control="open-list">选择轮次</button>
        <button type="button" data-round-control="latest">最新轮次</button>
      </div>
      <div class="attempt-round-data"></div>
    </section>
  </div>`;
  const split = roundPane.querySelector('.attempt-split');
  const body = roundPane.querySelector('.attempt-round-data');
  const filters = roundPane.querySelector('.attempt-filters');
  const rounds = roundPane.querySelector('.attempt-round-list');
  const pageNumber = roundPane.querySelector('.attempt-paging span');
  const jump = roundPane.querySelector('.attempt-jump');
  const jumpMessage = jump.querySelector('span');
  const newer = roundPane.querySelector('[data-round-control=newer]');
  const older = roundPane.querySelector('[data-round-control=older]');
  const latest = roundPane.querySelector('[data-round-control=latest]');
  const result = doc.createElement('div');
  result.className = 'attempt-trace';
  tracePane.append(result);
  sessionPane.classList.add('attempt-session');
  let controller, active = false, destroyed = false, catalog = [], indexed = false, section = 'round', filter = 'all', page = 0;
  let task = '', selected = null, lastUpdate = 0, observedStatus = '', inflight = null, pendingFocus = null;
  let selectionPainted = null, rendered = '', renderedSession = '', lastSection = '';
  const cache = new Map();
  const auxiliary = new Map();

  function note(text, retry=false) {
    initialNote.classList.toggle('has-message',Boolean(text));
    initialNote.dataset.error = String(retry);
    setText(initialNote.firstElementChild,text);
    initialNote.querySelector('button').hidden = !retry;
  }

  function mobile(to, focus=false) {
    if (split.dataset.mobilePane === to) return;
    split.dataset.mobilePane = to;
    if (focus) reveal(to === 'list' ? jump.querySelector('input') : roundPane.querySelector('[data-round-control=open-list]'));
  }

  function matching() {
    return catalog.filter(FILTERS.find(([key]) => key === filter)[2]);
  }

  function paintIndex() {
    const matched = matching(), totalPages = Math.max(1,Math.ceil(matched.length/PAGE_SIZE));
    page = Math.min(Math.max(0,page),totalPages-1);
    setText(roundPane.querySelector('[data-index-total]'),indexed?`共 ${count(catalog.length)} 轮`:'读取记录…');
    const shown = matched.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE);
    const existing = new Map([...rounds.children].map(li => [Number(li.dataset.round),li]));
    for (const [i,row] of shown.entries()) {
      let li = existing.get(row.round);
      existing.delete(row.round);
      if (!li) {
        li = doc.createElement('li');li.dataset.round = row.round;
        li.innerHTML = '<button type="button"><span class="attempt-round-number"></span><small></small><span class="attempt-round-summary"></span></button>';
        li.firstElementChild.addEventListener('click',() => selectRound(row.round,{reveal:true}));
      }
      const button = li.firstElementChild;
      button.setAttribute('aria-current',String(row.round===selected));
      button.dataset.issue = String(Boolean(row.issue));
      setText(button.querySelector('.attempt-round-number'),`第 ${count(row.round)} 轮`);
      setText(button.querySelector('small'),duration(row.elapsed_s)||'');
      const model = row.models.length ? row.models.join('、') : row.model_count>0?'模型请求':row.has_model_output?'模型输出':'';
      const tool = row.tools.length ? row.tools.map(toolTitle).join('、') : row.tool_count>0?'工具调用':'';
      setText(button.querySelector('.attempt-round-summary'),[model,tool].filter(Boolean).join(' · ')||roundState(row.status)[0]);
      if (rounds.children[i] !== li) rounds.insertBefore(li,rounds.children[i]||null);
    }
    for (const li of existing.values()) li.remove();
    roundPane.querySelector('[data-empty-index]').hidden = !indexed || shown.length>0;
    for (const [i,[key,label,allows]] of FILTERS.entries()) {
      const button = filters.children[i];
      setText(button,label+' '+count(catalog.filter(allows).length));
      button.setAttribute('aria-pressed',String(key===filter));
      button.disabled = !indexed;
    }
    newer.disabled = page===0;
    older.disabled = page+1>=totalPages;
    latest.disabled = !indexed || !catalog.length || selected===catalog[0]?.round;
    setText(pageNumber,matched.length ? `${count(page*PAGE_SIZE+1)}–${count(Math.min((page+1)*PAGE_SIZE,matched.length))} / ${count(matched.length)}` : '—');
  }

  function paintSelected() {
    const row = cache.get(selected);
    let html;
    if (row) html = roundContent(row,{runId:id,task,active});
    else if (!indexed || selected != null) html = '<div class="attempt-placeholder"><strong>正在读取轮次</strong></div>';
    else html = `<div class="attempt-placeholder"><strong>${active?'等待首条执行记录':'此子任务没有轮次记录'}</strong>
      <p>${tabs.buttons.get('session').hidden?'':'准备请求与会话汇总可在上方查看。'}</p></div>`;
    if (rendered !== html) {
      if (row && selectionPainted === selected) retainDisclosures(body,html);
      else body.innerHTML = html;
      rendered = html;selectionPainted = row?.round ?? null;
    }
    const alternate = body.querySelector('[data-round-action=model-filter]');
    if (alternate) alternate.hidden = !catalog.some(FILTERS[1][2]);
    for (const link of body.querySelectorAll('[data-round-anchor-link]')) {
      link.disabled = !roundAnchor(link.dataset.roundAnchorLink);
    }
    if (row && pendingFocus) {
      const {span} = pendingFocus;
      const cards = [...body.querySelectorAll('[data-focus-key]')];
      const exact = span?.call_id ? cards.find(node => node.dataset.focusKey===span.call_id)
        : span?.lane==='tool' ? cards.find(node => node.dataset.focusKey===span.id) : null;
      for (const node of cards) delete node.dataset.highlight;
      if (exact) exact.dataset.highlight = 'true';
      reveal(exact || body.querySelector('[data-round-anchor=heading]'));
      pendingFocus = null;
    }
  }

  function roundAnchor(name) {
    if (name==='model'||name==='tool') return body.querySelector(`[data-kind="${name}"]`);
    return body.querySelector('[data-round-anchor=observation]');
  }

  function paintExtra(view, data) {
    if (view === 'trace') {
      renderExecutionTrace(result,data,{onActivate:span => {
        if (span.lane === 'session' || span.round === 0) {
          openSection('session',span);
        } else if (Number.isInteger(span.round) && span.round>0) {
          selectRound(span.round,{reveal:true,span});
        }
      }});
      return;
    }
    const download = '/api/runs/'+encodeURIComponent(id)+'/download';
    const entries = [...list(data.preparation_calls),...list(data.session_calls)];
    const html = entries.length ? entries.map((call,sequence) => callCard(call,{download,active,sequence})).join('')
      : '<p class="attempt-muted">没有保存独立的准备请求或会话汇总。</p>';
    if (renderedSession !== html) {
      retainDisclosures(sessionPane,html);
      renderedSession = html;
    }
    if (pendingFocus?.span?.call_id) {
      const item = [...sessionPane.querySelectorAll('[data-focus-key]')].find(card => card.dataset.focusKey===pendingFocus.span.call_id);
      if (item) item.dataset.highlight='true';
      reveal(item);
      pendingFocus = null;
    }
  }

  function stopRequest() {
    inflight?.aborter.abort();
    inflight=null;
  }

  async function load({force=false}={}) {
    if (destroyed || doc.hidden || host.closest('[hidden]')) return;
    const view=section, round=view==='round'?selected:null;
    const key=`${view}/${round??''}`;
    if (inflight?.key===key && !force) return;
    stopRequest();
    const aborter=new doc.defaultView.AbortController();
    const reading={key,aborter};inflight=reading;
    const query={view,round,index:view==='round'&&(!indexed||active||force)};
    const hasCurrent=view==='round' ? cache.has(round) || indexed && round == null : auxiliary.has(view);
    if (!hasCurrent) note('读取执行记录…');
    try {
      const signal = AbortSignal.any([aborter.signal,AbortSignal.timeout(15000)]);
      const data = await request(id,query,signal);
      if (destroyed || inflight !== reading) return;
      note('');
      active = data.active ?? controller?.active === true;
      task = data.task_instruction || task;
      lastUpdate = Date.now();
      observedStatus = controller?.status;
      lastSection = view;
      if (view === 'round') {
        if (Array.isArray(data.index)) {
          indexed = true;
          catalog = data.index;
          const sessionButton = tabs.buttons.get('session');
          sessionButton.hidden = !(data.preparation_count || data.session_count);
        }
        if (data.round) {
          if (selected == null) {
            selected = data.round.round;
            const pos=matching().findIndex(item => item.round===selected);
            if(pos>=0)page=Math.floor(pos/PAGE_SIZE);
          }
          cache.delete(data.round.round);
          cache.set(data.round.round,data.round);
          if (cache.size>18) cache.delete(cache.keys().next().value);
        } else if (round != null && !cache.has(round)) {
          note(`未读取到第 ${count(round)} 轮的记录，可选择其他轮次。`,true);
          body.innerHTML = '<div class="attempt-placeholder"><strong>此轮记录暂不可用</strong></div>';
          rendered = body.innerHTML;
          pendingFocus = null;
          paintIndex();
          return;
        }
        paintIndex();
        paintSelected();
      } else {
        auxiliary.set(view,data);
        paintExtra(view,data);
      }
    } catch(error) {
      if (inflight !== reading || aborter.signal.aborted) return;
      note(error.name==='TimeoutError'?'读取执行记录超时，可重试。':'执行记录暂时无法读取，可重试。',true);
      if (!hasCurrent && view==='round') body.innerHTML='<div class="attempt-placeholder"><strong>记录暂不可用</strong></div>';
      rendered = body.innerHTML;
    } finally {
      if (inflight === reading) inflight = null;
    }
  }

  function selectRound(round, options={}) {
    if (!Number.isInteger(round) || round<1) return;
    selected=round;
    if (!matching().some(row => row.round===round)) filter='all';
    const index=matching().findIndex(row => row.round===round);
    if (index>=0) page=Math.floor(index/PAGE_SIZE);
    pendingFocus=options.reveal ? {span:options.span} : null;
    section='round';tabs.set('round');mobile('round');jumpMessage.hidden=true;
    paintIndex();paintSelected();
    if (!cache.has(round) || active && round===catalog[0]?.round) void load();
    else {stopRequest();note('');}
  }

  function useFilter(key) {
    filter=key;
    page=0;
    const next=matching();
    if (next.length) selectRound(next.some(row => row.round===selected) ? selected : next[0].round);
    else paintIndex();
  }

  function openSection(key,span) {
    if (key==='session') tabs.buttons.get(key).hidden=false;
    section=key;tabs.set(key);
    pendingFocus=span?{span}:null;
    if (key==='round') {
      paintIndex();
      paintSelected();
      if (!indexed||active||!cache.has(selected)&&selected!=null) void load();
      else {stopRequest();note('');}
    } else if (auxiliary.has(key) && !active) {
      stopRequest();note('');paintExtra(key,auxiliary.get(key));
    } else void load();
  }
  for (const [key,button] of tabs.buttons) {
    button.addEventListener('click',() => openSection(key));
  }
  for (const [key] of FILTERS) {
    const button=doc.createElement('button');button.type='button';
    button.addEventListener('click',() => useFilter(key));filters.append(button);
  }
  jump.addEventListener('submit',event => {
    event.preventDefault();
    const target=Number(jump.querySelector('input').value);
    if (indexed && !catalog.some(row => row.round===target)) {
      setText(jumpMessage,`未找到第 ${count(target)} 轮。`);
      jumpMessage.hidden=false;
      return;
    }
    selectRound(target,{reveal:true});
  });
  roundPane.querySelector('[data-round-control=open-list]').addEventListener('click',() => mobile('list',true));
  roundPane.querySelector('[data-round-control=close-list]').addEventListener('click',() => mobile('round',true));
  newer.addEventListener('click',() => {page--;paintIndex();});
  older.addEventListener('click',() => {page++;paintIndex();});
  latest.addEventListener('click',() => selectRound(catalog[0]?.round,{reveal:true}));
  body.addEventListener('click',event => {
    const button=event.target.closest('button');
    if (button?.dataset.roundAction==='model-filter') {
      useFilter('model');
      mobile('list');
      const match=rounds.querySelector('[aria-current=true]');
      if (match) reveal(match);
    }
    if (button?.dataset.roundAnchorLink) {
      reveal(roundAnchor(button.dataset.roundAnchorLink));
    }
  });
  initialNote.querySelector('button').addEventListener('click',() => load({force:true}));

  return {
    update(value) {
      controller=value;
      const wasActive=active;
      active=value.active===true;
      if (!indexed && section==='round') paintIndex();
      if (section==='round' && !rendered) paintSelected();
      if (inflight || doc.hidden || host.closest('[hidden]')) return;
      const loading = section==='round' ? !indexed : !auxiliary.has(section);
      const due = lastSection!==section || Date.now()-lastUpdate>2400;
      if (loading || (wasActive&&!active) || (active&&due) || observedStatus && observedStatus!==value.status) {
        void load({force:wasActive&&!active});
      }
    },
    focus(round) { selectRound(round,{reveal:true}); },
    refresh() {void load({force:true});},
    pause() {stopRequest();lastUpdate=0;},
    destroy() {destroyed=true;stopRequest();host.replaceChildren();},
  };
}

export function renderAttemptInspector(host,controller) {
  let entry=views.get(host);
  if (entry?.id!==controller?.run_id) {
    entry?.view.destroy();
    views.delete(host);
    if (!controller?.run_id) return;
    host.replaceChildren();
    entry={id:controller.run_id,view:createAttemptInspector(host,controller.run_id)};
    views.set(host,entry);
  }
  entry?.view.update(controller);
}

export function focusAttemptRound(host,id,round) {
  const entry=views.get(host);
  if (entry?.id===id) entry.view.focus(round);
}

export function refreshAttemptInspector(host) {
  views.get(host)?.view.refresh();
}

export function pauseAttemptInspector(host) {
  views.get(host)?.view.pause();
}


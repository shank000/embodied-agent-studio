const labels = {summary:'公开推理摘要', message:'模型公开输出', plan:'计划更新', tool:'工具调用'};
const phases = {
  loading:'准备环境', waiting_resource:'等待资源', thinking:'模型推理', inference:'模型推理',
  model_request:'模型推理', planning:'规划任务', executing:'工具执行', tool_call:'工具执行',
  observing:'采集观察', verifying:'环境验收', running:'执行中', cancelling:'停止中',
};
const english = /[A-Za-z]{2,}/;
const han = /\p{Script=Han}/u;
const pair = {sourceLanguage:'en', targetLanguage:'zh'};
const maxText = 1400;
const maxEntries = 4;
const frameStages = {before:'动作前',after:'动作后'};
function setText(node, text) {
  if(node.textContent!==text)node.textContent = text;
}

function waitBeforeNextPhrase(win,signal) {
  return new Promise(resolve=>{
    if(signal.aborted){resolve(false);return;}
    const finish=()=>{
      win.clearTimeout(timer);
      signal.removeEventListener('abort',finish);
      resolve(!signal.aborted);
    };
    const timer=win.setTimeout(finish,110);
    signal.addEventListener('abort',finish,{once:true});
  });
}

export function createLabPublicUpdates(doc, onRound) {
  const win = doc.defaultView;
  const reducedMotion = win.matchMedia?.('(prefers-reduced-motion: reduce)');
  const root = doc.createElement('section');
  root.className = 'lab-public-updates';
  root.hidden = true;
  root.setAttribute('aria-label','模型公开动态');
  root.innerHTML = `<header class="lab-public-heading">
    <h4>模型公开动态</h4>
    <button type="button" class="lab-public-translate" hidden></button>
  </header>
  <div class="lab-public-progress" role="status" hidden>
    <span class="lab-public-signal" aria-hidden="true"><i></i><i></i><i></i></span>
    <p class="lab-public-context"></p>
  </div>
  <div class="lab-public-scroll" role="region" aria-label="公开动态记录" tabindex="0">
    <p class="lab-public-note" role="status" hidden></p>
    <p class="lab-public-empty" hidden></p>
    <ol class="lab-public-list lab-public-latest" aria-label="最新公开动态"></ol>
    <details class="lab-public-history" hidden>
      <summary>更多动态 <span class="lab-public-history-count"></span></summary>
      <ol class="lab-public-list lab-public-history-list" aria-label="更多公开动态"></ol>
    </details>
  </div>`;
  const progress = root.querySelector('.lab-public-progress');
  const context = root.querySelector('.lab-public-context');
  const scroll = root.querySelector('.lab-public-scroll');
  const button = root.querySelector('.lab-public-translate');
  const note = root.querySelector('.lab-public-note');
  const empty = root.querySelector('.lab-public-empty');
  const latest = root.querySelector('.lab-public-latest');
  const history = root.querySelector('.lab-public-history');
  const historyCount = root.querySelector('.lab-public-history-count');
  const historyList = root.querySelector('.lab-public-history-list');
  const entries = new Map();
  let key = null, run = null, currentWork = null, timer = null, setup = null, session = null;
  let availability = null, translate = true, download = null, destroyed = false;

  function paintControls() {
    const needsTranslation = [...entries.values()].some(item=>item.english);
    const available = ['available','downloadable','downloading','setting','ready','error'].includes(availability);
    button.hidden = !needsTranslation || !available;
    button.disabled = availability==='setting';
    button.dataset.mode = availability==='ready'?'switch':'setup';
    setText(button,availability==='ready'?(translate?'显示原文':'显示中文'):
      availability==='setting'?'正在准备':'启用本地英译中');
    let status = '';
    if(needsTranslation && availability==='unavailable')status = '此浏览器暂不支持本地英译中，显示原文。';
    if(needsTranslation && availability==='error')status = '本地翻译准备失败，显示原文。';
    if(needsTranslation && availability==='setting')status = download===null?'正在准备本地翻译…':`正在下载语言包 · ${download}%`;
    note.hidden = !status;
    setText(note,status);
  }

  function paintEntry(entry) {
    const translated = translate && entry.english && entry.translation;
    const text = translated || entry.text;
    setText(entry.body,text);
    setText(entry.origin,translated?(entry.state==='working'?'本地翻译中':'本地译文'):
      entry.english?(entry.state==='working'&&translate?'正在本地翻译':'原文'):'');
    entry.origin.hidden = !entry.origin.textContent;
    const long = text.length > (han.test(text)?64:120) || text.split('\n',5).length > 4;
    entry.more.hidden = !long;
    entry.row.dataset.preview = String(long && !entry.expanded);
    entry.row.dataset.streaming = String(entry.state==='working' && translate);
    entry.more.setAttribute('aria-expanded',String(entry.expanded));
    setText(entry.more,entry.expanded?'收起正文':'展开正文');
  }

  function updateEntry(entry, value) {
    if(entry.text!==value.text || entry.english!==value.english) {
      if(currentWork?.entry===entry)cancelWork();
      entry.translation = '';
      entry.state = 'idle';
    }
    Object.assign(entry,value);
    setText(entry.kindLabel,`${labels[entry.kind]}${entry.truncated?' · 节选':''}`);
    entry.row.dataset.kind = entry.kind;
    const hasRound = Number.isInteger(entry.round) && entry.round>=0;
    entry.roundButton.hidden = !hasRound || !run || typeof onRound!=='function';
    if(hasRound){
      const roundLabel = entry.round===0?'准备阶段':`第 ${entry.round} 轮`;
      setText(entry.roundButton,roundLabel);
      entry.roundButton.title = `查看${roundLabel}的执行详情`;
    }
    entry.alignment.hidden = !hasRound || entry.round!==value.frameRound;
    setText(entry.alignment,value.frameStage?`同轮 · ${value.frameStage}`:'同轮画面');
    paintEntry(entry);
  }

  function newEntry() {
    const row = doc.createElement('li');
    row.innerHTML = `<div class="lab-public-row-meta">
      <strong></strong><span class="lab-public-origin" hidden></span>
      <button type="button" class="lab-public-round" hidden></button>
    </div><span class="lab-public-alignment" hidden></span>
    <p dir="auto"></p><button type="button" class="lab-public-more" hidden></button>`;
    const entry = {row, kindLabel:row.querySelector('strong'), origin:row.querySelector('span'),
      roundButton:row.querySelector('.lab-public-round'), alignment:row.querySelector('.lab-public-alignment'),
      more:row.querySelector('.lab-public-more'), body:row.querySelector('p'),
      state:'idle', translation:'', expanded:false};
    entry.roundButton.addEventListener('click',()=>{
      if(run && Number.isInteger(entry.round) && entries.get(entry.key)===entry)onRound?.(entry.round,run);
    });
    entry.more.addEventListener('click',()=>{
      entry.expanded = !entry.expanded;
      paintEntry(entry);
    });
    return entry;
  }

  function cancelWork() {
    if(timer!==null)win.clearTimeout(timer);
    timer = null;
    if(!currentWork)return;
    const {entry,controller} = currentWork;
    currentWork = null;
    controller.abort();
    if(entry.state==='working') {
      entry.state = 'idle';
      entry.translation = '';
      paintEntry(entry);
    }
  }

  function schedule() {
    if(timer!==null || currentWork || !session || !translate || root.hidden || doc.hidden || destroyed)return;
    if(![...entries.values()].some(entry=>entry.english&&entry.state==='idle'))return;
    timer = win.setTimeout(()=>{
      timer = null;
      void translateNext();
    },180);
  }

  async function translateNext() {
    if(!session || !translate || root.hidden || doc.hidden || destroyed || currentWork)return;
    const entry = [...entries.values()].find(item=>item.english&&item.state==='idle');
    if(!entry)return;
    const controller = new AbortController();
    const work = {entry,controller};
    currentWork = work;
    entry.state = 'working';
    paintEntry(entry);
    let output = '';
    try {
      const signal = AbortSignal.any([controller.signal,AbortSignal.timeout(18000)]);
      const stream = session.translateStreaming(entry.text,{signal});
      let pacingSteps=0;
      for await (const chunk of stream) {
        if(currentWork!==work || signal.aborted)return;
        // A browser may deliver a whole sentence in one chunk. Give longer
        // chunks a few visible paint intervals without delaying the first text.
        const chars=Array.from(chunk);
        const width=reducedMotion?.matches?chars.length:Math.max(14,Math.ceil(chars.length/6));
        let offset=0;
        while(offset<chars.length) {
          const slice=offset>0&&pacingSteps<8;
          if(slice){
            if(!await waitBeforeNextPhrase(win,signal)||currentWork!==work)return;
            pacingSteps++;
          }
          const end=offset===0||slice?offset+width:chars.length;
          output+=chars.slice(offset,end).join('');
          offset=end;
          entry.translation=output;
          paintEntry(entry);
        }
      }
      if(currentWork!==work)return;
      entry.state = output.trim()?'done':'error';
    } catch {
      if(currentWork!==work)return;
      entry.translation = '';
      entry.state = 'error';
    } finally {
      if(currentWork===work) {
        currentWork = null;
        if(entry.state==='working') {
          entry.translation = '';
          entry.state = 'error';
        }
        paintEntry(entry);
        schedule();
      }
    }
  }

  function createTranslator() {
    if(!win.Translator || setup || session || destroyed)return;
    const controller = new AbortController();
    setup = controller;
    availability = 'setting';
    download = null;
    paintControls();
    void (async()=>{
      try {
        const model = await win.Translator.create({...pair,signal:controller.signal,monitor(monitor){
          monitor.addEventListener('downloadprogress',event=>{
            if(setup!==controller)return;
            if(Number.isFinite(event.loaded))download = Math.round(Math.min(1,Math.max(0,event.loaded))*100);
            paintControls();
          });
        }});
        if(setup!==controller || destroyed) {
          model?.destroy?.();
          return;
        }
        if(typeof model?.translateStreaming!=='function') {
          model?.destroy?.();
          availability = 'unavailable';
          return;
        }
        session = model;
        availability = 'ready';
      } catch {
        if(setup===controller)availability = 'error';
      } finally {
        if(setup===controller) {
          setup = null;
          paintControls();
          schedule();
        }
      }
    })();
  }

  function checkTranslator() {
    if(availability!==null || ![...entries.values()].some(item=>item.english))return;
    if(typeof win.Translator?.availability!=='function' || typeof win.Translator?.create!=='function') {
      availability = 'unavailable';
      return;
    }
    availability = 'checking';
    void (async()=>{
      try {
        const result = await win.Translator.availability(pair);
        if(destroyed)return;
        availability = ['available','downloadable','downloading'].includes(result)?result:'unavailable';
        if(availability==='available')createTranslator();
      } catch {
        if(destroyed)return;
        availability = 'unavailable';
      }
      paintControls();
    })();
  }

  button.addEventListener('click',()=>{
    if(!session) {
      createTranslator();
      return;
    }
    translate = !translate;
    if(!translate)cancelWork();
    for(const entry of entries.values())paintEntry(entry);
    paintControls();
    schedule();
  });
  const visibilityChange = ()=>{if(doc.hidden)cancelWork();else schedule();};
  doc.addEventListener('visibilitychange',visibilityChange);

  function update({key: nextKey, active, runId, round, phase, frameRound, framePhase, updates} = {}) {
    if(destroyed)return;
    root.hidden = !active;
    if(!active || key!==nextKey || run!==(runId??null)) {
      cancelWork();
      entries.clear();
      latest.replaceChildren();
      historyList.replaceChildren();
      history.open = false;
      scroll.scrollTop = 0;
      key = active?nextKey:null;
      run = active?runId??null:null;
    }
    if(!active)return;
    const stage = Object.hasOwn(phases,phase)?phases[phase]:typeof phase==='string'&&han.test(phase)?phase:'';
    progress.dataset.stage = run&&stage==='模型推理'?'thinking':
      stage==='工具执行'?'acting':stage==='环境验收'?'checking':'waiting';
    setText(context,[Number.isInteger(round)?(round===0?'准备阶段':`第 ${round} 轮`):'',stage].filter(Boolean).join(' · '));
    progress.hidden = !context.textContent;
    const frameStage = Object.hasOwn(frameStages,framePhase)?frameStages[framePhase]:'';
    const unique = new Set();
    const recent = [];
    if(Array.isArray(updates))for(let index=updates.length-1;index>=Math.max(0,updates.length-16);index--) {
      const value = updates[index];
      if(value?.key==null || !Object.hasOwn(labels,value.kind) || typeof value.text!=='string')continue;
      const text = value.text.trim();
      const id = String(value.key);
      if(!text || unique.has(id))continue;
      unique.add(id);
      recent.push({key:id,round:value.round,kind:value.kind,text:text.slice(0,maxText),
        english:english.test(text)&&!han.test(text),truncated:value.truncated===true||text.length>maxText,frameRound,frameStage});
    }
    // A burst of tool calls should never replace the most recent narrative
    // while the reader or local translator is still following it.
    const lead = recent.find(item=>item.kind!=='tool')??recent[0];
    const visible = lead?[lead,...recent.filter(item=>item!==lead).slice(0,maxEntries-1)]:[];
    const leadCount = lead&&recent[0]!==lead?2:visible.length?1:0;
    const currentKeys = new Set(visible.map(value=>value.key));
    const shown = visible.map(value=>{
      const entry = entries.get(value.key)??newEntry();
      updateEntry(entry,value);
      return entry;
    });
    for(const entry of entries.values())if(!currentKeys.has(entry.key)) {
      if(currentWork?.entry===entry)cancelWork();
      entry.row.remove();
    }
    entries.clear();
    for(const [index,entry] of shown.entries()) {
      entries.set(entry.key,entry);
      const target = index<leadCount?latest:historyList;
      const position = index<leadCount?index:index-leadCount;
      entry.row.dataset.sideEvent = String(leadCount===2&&index===1);
      if(target.children[position]!==entry.row){
        const focus = entry.row.contains(doc.activeElement)?doc.activeElement:null;
        if(focus && index>=leadCount)history.open = true;
        target.insertBefore(entry.row,target.children[position]??null);
        focus?.focus({preventScroll:true});
      }
    }
    latest.hidden = !shown.length;
    const historyLength = shown.length-leadCount;
    history.hidden = historyLength===0;
    setText(historyCount,`${historyLength} 条`);
    empty.hidden = !!shown.length;
    const emptyText = {
      thinking:'等待模型返回公开动态。',
      acting:'工具正在执行，结果记录后会显示在这里。',
      checking:'正在读取环境验收结果。',
      waiting:run?'尚未收到可展示的公开动态。':'开始执行后将在这里显示模型公开动态。',
    }[progress.dataset.stage];
    setText(empty,emptyText);
    checkTranslator();
    paintControls();
    schedule();
  }

  function destroy() {
    destroyed = true;
    cancelWork();
    setup?.abort();
    setup = null;
    session?.destroy?.();
    session = null;
    doc.removeEventListener('visibilitychange',visibilityChange);
    entries.clear();
    root.remove();
  }
  return {root,update,destroy};
}

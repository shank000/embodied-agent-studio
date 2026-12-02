// Task-oriented documentation. Navigation only; never starts a model or simulation.
import './manual.css';
import {loadManualContent} from './manual_loader.js';

export const manualTopics = [
  ['start','第一次闭环任务',''],
  ['apis','模型 API 参考',''],
  ['qwen','使用 Qwen 模型',''],
  ['harness','选择 Harness 与模式',''],
  ['router','配置概率 Router',''],
  ['troubleshooting','结果解读与排错',''],
  ['training','训练与批量评测',''],
  ['community','技能库与个人中心',''],
  ['native','具身 Harness 参考',''],
  ['autonomy','自主工具接口参考',''],
  ['usage','平台完整参考',''],
];
export function manualMatches(topic,query) {
  return query.trim().toLocaleLowerCase().split(/\s+/).every(token=>topic.join(' ').toLocaleLowerCase().includes(token));
}
export function initManual({loadContent=()=>loadManualContent(),content:initialContent}={}) {
  const nav=document.querySelector('.workspace-nav');
  const button=document.createElement('button');button.type='button';button.dataset.page='manual';button.textContent='使用手册';nav.append(button);
  const view=document.createElement('section');view.id='manual-view';view.className='research-view manual-view';view.hidden=true;
  view.innerHTML='<aside class="manual-index panel"><label for="manual-search">查找帮助</label><input id="manual-search" type="search" placeholder="搜索手册" autocomplete="off"><nav aria-label="使用手册目录" id="manual-topics"></nav><p id="manual-search-status" role="status"></p><details class="manual-outline"><summary>本页目录</summary><nav></nav></details></aside><article class="manual-article panel" id="manual-article" tabindex="-1"><div id="manual-load-status"><p role="status">进入手册后加载正文。</p><button type="button" class="secondary" hidden>重试加载手册</button></div><div class="manual-article-body"></div><section id="manual-reference" aria-label="当前工作台接口与配置参考" hidden></section></article>';
  document.querySelector('#workspace-view').after(view);
  const list=view.querySelector('#manual-topics'),article=view.querySelector('#manual-article'),content=view.querySelector('.manual-article-body'),reference=view.querySelector('#manual-reference'),outline=view.querySelector('.manual-outline nav');
  const index=view.querySelector('.manual-index'),directory=document.createElement('button');
  index.id='manual-directory-panel';directory.id='manual-directory-toggle';directory.type='button';directory.textContent='目录与搜索';
  directory.hidden=true;directory.setAttribute('aria-controls',index.id);directory.setAttribute('aria-expanded','false');view.prepend(directory);
  function setDirectory(open){index.hidden=!open;directory.setAttribute('aria-expanded',String(open));}
  directory.addEventListener('click',()=>{
    setDirectory(index.hidden);
    if(!index.hidden)view.querySelector('#manual-search').focus();
  });
  index.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&view.classList.contains('manual-guided')&&!index.hidden){event.preventDefault();setDirectory(false);directory.focus();}
  });
  button.addEventListener('click',()=>{for(const item of nav.querySelectorAll('button,a'))item.title=item.getAttribute('aria-label')||item.textContent.trim();});
  let selected='start',contentReady=false,loading=null,pendingQuery='',pendingShow={};
  let parseMarkdown;
  const loadStatus=view.querySelector('#manual-load-status'),loadMessage=loadStatus.querySelector('p'),retry=loadStatus.querySelector('button');
  function acceptContent(resource){
    if(typeof resource?.parseManual!=='function'||manualTopics.some(([id])=>typeof resource.documents?.[id]!=='string'))throw Error('手册资源不完整，请重试。');
    for(const topic of manualTopics)topic[2]=resource.documents[topic[0]];
    parseMarkdown=resource.parseManual;contentReady=true;
  }
  function load(){
    if(contentReady)return Promise.resolve();
    if(loading)return loading;
    loadStatus.hidden=false;retry.hidden=true;loadMessage.textContent='正在加载手册正文…';view.setAttribute('aria-busy','true');
    loading=Promise.resolve().then(loadContent).then(resource=>{
      acceptContent(resource);loadStatus.hidden=true;
      // Loading a document must never navigate or steal focus after the user leaves.
      show(selected,{...pendingShow,focus:pendingShow.focus&&!view.hidden});filter(pendingQuery);
    }).catch(error=>{
      contentReady=false;loadStatus.hidden=false;
      loadMessage.textContent='手册加载失败：'+error.message;retry.hidden=false;
    }).finally(()=>{view.setAttribute('aria-busy','false');loading=null;});
    return loading;
  }
  retry.addEventListener('click',load);
  button.addEventListener('click',load);
  if(initialContent)acceptContent(initialContent);
  function show(id,{focus=false,searching=false}={}) {
    const topic=manualTopics.find(item=>item[0]===id);if(!topic)return;
    selected=id;
    if(!contentReady){pendingShow={focus,searching};void load();return;}
    article.querySelector('.guide-pager')?.remove();
    content.innerHTML=parseMarkdown(topic[2].replace(/^# EmbodiWorks 使用指南/m,'# TierAct 使用指南'));
    reference.hidden=id!=='autonomy';outline.replaceChildren();
    for(const [index,heading] of [...content.querySelectorAll('h2')].entries()){
      heading.id='manual-section-'+id+'-'+index;
      const link=document.createElement('a');link.href='#'+heading.id;link.textContent=heading.textContent;
      link.addEventListener('click',event=>{event.preventDefault();heading.scrollIntoView({block:'start',behavior:'auto'});});
      outline.append(link);
    }
    const headings=[...content.querySelectorAll('h2')];
    const wizard=content.querySelector('.guide-wizard'),panels=[];
    let previous,next;
    let copyFeedbackVersion=0;
    article.classList.toggle('has-guide',Boolean(wizard));
    view.classList.toggle('manual-guided',Boolean(wizard));directory.hidden=!wizard;
    setDirectory(!wizard||searching);
    if(wizard){
      content.classList.add('is-guided');
      for(const heading of headings){
        const section=document.createElement('section');section.className='guide-stage';section.setAttribute('aria-labelledby',heading.id);
        content.insertBefore(section,heading);
        let node=heading;
        while(node){const after=node.nextSibling;section.append(node);if(!after||after.nodeName==='H2')break;node=after;}
        panels.push(section);
      }
    }else content.classList.remove('is-guided');
    const steps=[...content.querySelectorAll('.guide-flow>span')].map((span,index)=>{
      const button=document.createElement('button');button.type='button';button.className='guide-step';button.innerHTML=span.innerHTML;button.setAttribute('aria-label',span.textContent);
      button.addEventListener('click',()=>{if(wizard||index===0){article.scrollTop=0;content.scrollTop=0;}else headings[index]?.scrollIntoView({block:'start',behavior:'auto'});markStep(index);});span.replaceWith(button);return button;
    });
    function markStep(index){
      steps.forEach((step,i)=>step.setAttribute('aria-current',i===index?'step':'false'));
      panels.forEach((panel,i)=>panel.hidden=i!==index);
      if(previous){previous.disabled=index===0;previous.dataset.index=String(index-1);next.hidden=index===steps.length-1;next.dataset.index=String(index+1);next.textContent='下一步：'+headings[index+1]?.textContent;}
    }
    if(wizard){
      const footer=document.createElement('nav');footer.className='guide-pager';footer.setAttribute('aria-label','教程翻页');
      previous=document.createElement('button');previous.type='button';previous.textContent='上一步';
      next=document.createElement('button');next.type='button';
      for(const button of [previous,next])button.addEventListener('click',()=>{markStep(Number(button.dataset.index));article.scrollTop=0;content.scrollTop=0;});
      footer.append(previous,next);article.append(footer);
      for(const route of content.querySelectorAll('[data-guide-route]'))route.addEventListener('click',()=>{
        const value=route.dataset.guideRoute;
        if(value!==wizard.dataset.route){
          copyFeedbackVersion++;
          const status=content.querySelector('.guide-copy-status');
          if(status)status.textContent='';
        }
        wizard.dataset.route=value;
        for(const item of content.querySelectorAll('[data-guide-route]'))item.setAttribute('aria-pressed',String(item===route));
        for(const panel of content.querySelectorAll('[data-route-panel]'))panel.hidden=panel.dataset.routePanel!==value;
      });
    }
    view.querySelector('.manual-outline').hidden=steps.length>0;
    markStep(0);
    article.onscroll=()=>{
      if(!steps.length||wizard)return;
      const atEnd=article.scrollHeight>article.clientHeight&&article.scrollTop+article.clientHeight>=article.scrollHeight-3;
      const cutoff=article.getBoundingClientRect().top+120;
      let current=0;
      headings.slice(0,steps.length).forEach((heading,index)=>{if(heading.getBoundingClientRect().top<=cutoff)current=index;});
      markStep(atEnd?steps.length-1:current);
    };
    for(const link of content.querySelectorAll('a[href]')){
      const href=link.getAttribute('href');
      if(href.startsWith('#manual-')){
        link.addEventListener('click',event=>{const next=href.slice(8);if(manualTopics.some(item=>item[0]===next)){event.preventDefault();view.querySelector('#manual-search').value='';filter('');show(next,{focus:true});}});
      }else if(/^https?:\/\//.test(href)){link.target='_blank';link.rel='noopener noreferrer';}
      else if(!href.startsWith('#')&&!href.startsWith('/')){
        const topicId=href.replace(/^docs\//,'').replace(/\.md$/,'').replace(/[^a-z0-9_-]/gi,'').toLowerCase();
        if(manualTopics.some(item=>item[0]===topicId)){
          link.href='#manual-'+topicId;
          link.addEventListener('click',event=>{event.preventDefault();view.querySelector('#manual-search').value='';filter('');show(topicId,{focus:true});});
        }else{
          link.href='#manual';
        }
      }
    }
    const guideImages=[...content.querySelectorAll('img')];
    if(guideImages.length){
      const imageStatus=document.createElement('div');imageStatus.className='manual-image-status';imageStatus.hidden=true;imageStatus.setAttribute('role','status');
      imageStatus.innerHTML='<span>图示加载失败，可重试。</span><button type="button">重新加载图示</button>';
      const imageRetry=imageStatus.querySelector('button'),failedImages=new Set();
      const imageMessage=imageStatus.querySelector('span');
      const anchor=content.querySelector('.guide-flow')||content.querySelector('h1');anchor.after(imageStatus);
      for(const image of guideImages){
        image.addEventListener('error',()=>{failedImages.add(image);imageStatus.hidden=false;imageRetry.disabled=false;imageMessage.textContent='图示加载失败，可重试。';});
        image.addEventListener('load',()=>{failedImages.delete(image);if(!failedImages.size){imageStatus.hidden=true;imageRetry.disabled=false;}});
      }
      imageRetry.addEventListener('click',()=>{
        imageRetry.disabled=true;imageMessage.textContent='正在重新加载图示…';
        for(const image of failedImages){const src=image.getAttribute('src');image.removeAttribute('src');image.setAttribute('src',src);}
      });
    }
    for(const copy of content.querySelectorAll('[data-copy-text]')){
      copy.addEventListener('click',async()=>{
        const status=content.querySelector('.guide-copy-status'),feedbackVersion=copyFeedbackVersion;
        try{
          await navigator.clipboard.writeText(copy.dataset.copyText);
          if(status&&feedbackVersion===copyFeedbackVersion)status.textContent=copy.getAttribute('aria-label')==='复制模型名称'?'模型名称已复制':'API 地址已复制';
        }catch{
          if(status&&feedbackVersion===copyFeedbackVersion)status.textContent='无法访问剪贴板，请选中参数手动复制。';
        }
      });
    }
    for(const action of content.querySelectorAll('[data-guide-action]')){
      action.addEventListener('click',()=>{if(['workbench','model-config'].includes(action.dataset.guideAction)){nav.querySelector('[data-page="workspace"]')?.click();if(action.dataset.guideAction==='model-config'){document.querySelector('#agent-tab')?.click();document.querySelector('[aria-label="配置模型连接与 Router"]')?.click();}}});
    }
    article.scrollTop=0;
    for(const item of list.querySelectorAll('[data-topic]'))item.setAttribute('aria-current',item.dataset.topic===id?'page':'false');
    if(focus)article.focus({preventScroll:true});
  }
  function filter(query) {
    pendingQuery=query;
    if(!contentReady){void load();return;}
    let count=0;
    if(query)referenceGroup.open=true;
    for(const item of list.querySelectorAll('[data-topic]')){item.hidden=!manualMatches(manualTopics.find(topic=>topic[0]===item.dataset.topic),query);if(!item.hidden)count++;}
    for(const group of list.querySelectorAll('.manual-topic-group,.manual-reference-topics'))group.hidden=[...group.querySelectorAll('[data-topic]')].every(item=>item.hidden);
    view.querySelector('#manual-search-status').textContent=query?count?count+' 篇相关说明':'没有匹配内容，试试模型名称或错误代码。':'';
    if(count&&list.querySelector('[data-topic="'+selected+'"]').hidden)show([...list.querySelectorAll('[data-topic]')].find(item=>!item.hidden).dataset.topic,{searching:true});
  }
  const referenceGroup=document.createElement('details');referenceGroup.className='manual-reference-topics';referenceGroup.innerHTML='<summary>技术参考</summary>';const referenceList=document.createElement('div');referenceGroup.append(referenceList);
  const taskGroup=document.createElement('div');taskGroup.className='manual-topic-group';taskGroup.innerHTML='<h3>任务指南</h3>';
  const referenceBasics=document.createElement('div');referenceBasics.className='manual-topic-group';referenceBasics.innerHTML='<h3>配置与评估</h3>';
  list.append(taskGroup,referenceBasics);
  for(const [id,title] of manualTopics){
    const item=document.createElement('button');item.type='button';item.dataset.topic=id;item.textContent=title;
    item.addEventListener('click',()=>show(id,{focus:true}));( ['native','autonomy','usage'].includes(id)?referenceList:['start','qwen'].includes(id)?taskGroup:referenceBasics).append(item);
  }
  list.append(referenceGroup);
  view.querySelector('#manual-search').addEventListener('input',event=>filter(event.target.value.trim()));
  if(contentReady){loadStatus.hidden=true;show('start');}
  return {load};
}

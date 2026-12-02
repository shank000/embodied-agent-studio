// Keep native amounts separate. Only values without a second official currency
// need conversion through the user's existing display-currency preference.
export const moneyNumber=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0;
export function emptyMoney(){
  return {usdLow:0,usdHigh:0,cnyLow:0,cnyHigh:0,
    convertUsdLow:0,convertUsdHigh:0,convertCnyLow:0,convertCnyHigh:0,entries:0};
}
export function moneyEntry(usdLow,usdHigh,cnyLow,cnyHigh){
  const usd=moneyNumber(usdLow)&&moneyNumber(usdHigh)&&usdHigh>=usdLow;
  const cny=moneyNumber(cnyLow)&&moneyNumber(cnyHigh)&&cnyHigh>=cnyLow;
  if(!usd&&!cny)return null;
  return {entries:1,usdLow:usd?usdLow:0,usdHigh:usd?usdHigh:0,cnyLow:cny?cnyLow:0,cnyHigh:cny?cnyHigh:0,
    convertUsdLow:usd&&!cny?usdLow:0,convertUsdHigh:usd&&!cny?usdHigh:0,
    convertCnyLow:cny&&!usd?cnyLow:0,convertCnyHigh:cny&&!usd?cnyHigh:0};
}
export function addMoney(target,entry){
  if(entry)for(const key of Object.keys(target))target[key]+=entry[key];
}
export function savedMoney(cost={},reference=false){
  const stem=reference?'reference_':'', known='known_'+stem+'amount';
  const exact=cost[stem+'amount_usd'],flag=cost[known+'_available']===true;
  let usd=moneyNumber(exact)?exact:flag&&moneyNumber(cost[known+'_usd'])?cost[known+'_usd']:null;
  const native=cost['source_'+stem+'amount_cny'],nativeKnown=cost['source_'+known+'_cny'];
  const cny=moneyNumber(native)?native:moneyNumber(nativeKnown)&&(nativeKnown>0||flag||cost.status==='complete')?nativeKnown:null;
  if(exact==null&&usd===0&&cny>0)usd=null;
  const low=cost[stem+'amount_min_usd'],high=cost[stem+'amount_max_usd'];
  const range=moneyNumber(low)&&moneyNumber(high)&&low<=high;
  const cnyLow=cost['source_'+stem+'amount_min_cny'],cnyHigh=cost['source_'+stem+'amount_max_cny'];
  const cnyRange=moneyNumber(cnyLow)&&moneyNumber(cnyHigh)&&cnyLow<=cnyHigh;
  // A known subtotal cannot substitute for a full upper bound.
  return moneyEntry(range?low:usd,range?high:usd,cnyRange?cnyLow:range&&low!==high?null:cny,
    cnyRange?cnyHigh:range&&low!==high?null:cny);
}
const moneyAttributes=['currencyAmount','currencyUpper','currencyApprox','currencyNativeLow','currencyNativeHigh',
  'currencyConvertUsd','currencyConvertUsdHigh','currencyConvertCny','currencyConvertCnyHigh'];
export function clearMoney(node){
  for(const key of moneyAttributes)if(key in node.dataset)delete node.dataset[key];
  node.removeAttribute('title');
}
export function showMoney(node,money){
  if(!money?.entries){clearMoney(node);return false;}
  const data={currencyAmount:money.usdLow,currencyApprox:true,currencyUpper:money.usdHigh,
    currencyNativeLow:money.cnyLow,currencyNativeHigh:money.cnyHigh,
    currencyConvertUsd:money.convertUsdLow,currencyConvertUsdHigh:money.convertUsdHigh,
    currencyConvertCny:money.convertCnyLow,currencyConvertCnyHigh:money.convertCnyHigh};
  let changed=false;
  for(const [key,value] of Object.entries(data)){
    const raw=String(value);
    if(node.dataset[key]!==raw){node.dataset[key]=raw;changed=true;}
  }
  // An unmounted currency control still needs meaningful initial text. The shared
  // observer applies the saved preference for mounted controls immediately after this.
  if(changed&&!node.textContent.includes('¥')){
    const onlyCny=money.convertCnyHigh>0&&!money.usdHigh;
    const low=onlyCny?money.cnyLow:money.usdLow,high=onlyCny?money.cnyHigh:money.usdHigh;
    const number=value=>value>0&&value<1e-6?value.toExponential(3):value.toFixed(6);
    node.textContent=`≈ ${onlyCny?'¥':'USD'} ${number(low)}${high>low?' – '+number(high):''}`;
  }
  return true;
}
const officialHosts=new Set(['developers.openai.com','platform.openai.com','openai.com','api-docs.deepseek.com',
  'platform.claude.com','docs.anthropic.com','anthropic.com','help.aliyun.com','www.alibabacloud.com','docs.qwencloud.com','platform.qianwenai.com',
  'platform.kimi.com','platform.kimi.ai','docs.bigmodel.cn','docs.z.ai','www.siliconflow.cn','openrouter.ai',
  'aistudio.google.com','ai.google.dev','docs.x.ai','docs.mistral.ai']);
export function officialPriceUrl(candidate){
  if(typeof candidate!=='string')return null;
  try{
    const url=new URL(candidate);
    return url.protocol==='https:'&&officialHosts.has(url.hostname)&&!url.username&&!url.password&&!url.port&&
      !url.search&&!url.hash&&url.pathname.startsWith('/')?url.href:null;
  }catch{return null;}
}

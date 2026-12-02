// Reference snapshot retrieved from the named ECB feed on 2026-11-15.
// Display conversion only; this is not a live FX quote or a billing change.
export const referenceExchangeRate=Object.freeze({rate:6.6719,date:'2026-11-13',source:'https://api.frankfurter.dev/v2/providers/ecb/rate/usd/cny'});
const storageKey='tieract.display-currency.v1';
const installations=new WeakMap();
export function formatCurrencyAmount(amount,currency='USD',rate=referenceExchangeRate.rate,approximate=false){
  if(typeof amount!=='number'||!Number.isFinite(amount)||amount<0)return '费用待确认';
  const converted=currency==='CNY'?amount*rate:amount;
  if(!Number.isFinite(converted)||converted<0||currency==='CNY'&&(!Number.isFinite(rate)||rate<=0))return '费用待确认';
  const value=converted>0&&converted<1e-8?converted.toExponential(3):converted.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:8});
  return `${currency==='CNY'||approximate?'≈ ':''}${currency==='CNY'?'¥':'USD'} ${value}`;
}
export function installCurrencyDisplay(doc=document){
  if(installations.has(doc))return installations.get(doc);
  const win=doc.defaultView,controls=new Map();let pending=false,disposed=false;
  let preference={currency:'USD',rate:referenceExchangeRate.rate,custom:false};
  try{const saved=JSON.parse(win.localStorage.getItem(storageKey));if(saved&&['USD','CNY'].includes(saved.currency))preference={currency:saved.currency,rate:saved.custom&&Number.isFinite(saved.rate)&&saved.rate>0&&saved.rate<=10000?saved.rate:referenceExchangeRate.rate,custom:saved.custom===true&&Number.isFinite(saved.rate)&&saved.rate>0&&saved.rate<=10000};}catch{}
  const save=()=>{try{win.localStorage.setItem(storageKey,JSON.stringify(preference));}catch{}render();};
  function createControl(key){
    const root=doc.createElement('div');root.className='currency-control';root.dataset.currencyControl=key;
    root.innerHTML='<div class="currency-switch" role="group" aria-label="费用显示币种"><button type="button" data-currency="USD" aria-pressed="true">美元</button><button type="button" data-currency="CNY" aria-pressed="false">人民币</button></div>';
    for(const button of root.querySelectorAll('[data-currency]'))button.addEventListener('click',()=>{preference.currency=button.dataset.currency;save();});
    controls.set(key,root);return root;
  }
  function mount(){
    for(const host of doc.querySelectorAll('[data-currency-controls],[data-currency-host]')){
      const key=host.dataset.currencyControls||host.dataset.currencyHost;
      const root=controls.get(key)||createControl(key),target=host.hasAttribute('data-currency-host')?host.querySelector('dt')||host:host;
      if(root.parentElement!==target)target.append(root);
    }
  }
  function render(){
    if(disposed)return;pending=false;mount();
    for(const root of controls.values()){
      for(const button of root.querySelectorAll('[data-currency]')){const selected=String(button.dataset.currency===preference.currency);if(button.getAttribute('aria-pressed')!==selected)button.setAttribute('aria-pressed',selected);}
    }
    for(const node of doc.querySelectorAll('[data-currency-amount]')){
      const currency=preference.currency,raw=node.dataset.currencyAmount;
      let amount=raw.trim()===''?NaN:Number(raw),upper=Number(node.dataset.currencyUpper);
      let rate=preference.rate;
      if(currency==='CNY'&&node.hasAttribute('data-currency-native-low')){
        const converted=Number(node.dataset.currencyConvertUsd)*rate;
        amount=Number(node.dataset.currencyNativeLow)+converted;
        upper=Number(node.dataset.currencyNativeHigh)+Number(node.dataset.currencyConvertUsdHigh??node.dataset.currencyConvertUsd)*rate;
        rate=1;
      }else if(currency==='USD'&&node.hasAttribute('data-currency-convert-cny')){
        amount+=Number(node.dataset.currencyConvertCny)/rate;
        upper+=Number(node.dataset.currencyConvertCnyHigh??node.dataset.currencyConvertCny)/rate;
      }
      let text=formatCurrencyAmount(amount,currency,rate,node.dataset.currencyApprox==='true');
      if(Number.isFinite(upper)&&upper>amount){
        const bound=formatCurrencyAmount(upper,currency,rate,true);
        text+=' – '+bound.replace(/^≈ (?:USD|¥) /,'');
      }
      if(node.textContent!==text)node.textContent=text;
      const title=currency==='CNY'?'人民币估算':'美元计价';if(node.title!==title)node.title=title;
    }
  }
  const schedule=()=>{if(!pending&&!disposed){pending=true;Promise.resolve().then(render);}};
  const observer=new win.MutationObserver(schedule);observer.observe(doc.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['data-currency-amount','data-currency-upper','data-currency-native-low','data-currency-native-high','data-currency-convert-usd','data-currency-convert-usd-high','data-currency-convert-cny','data-currency-convert-cny-high','data-currency-approx','data-currency-host']});
  render();
  const dispose=()=>{disposed=true;observer.disconnect();for(const root of controls.values())root.remove();installations.delete(doc);};installations.set(doc,dispose);return dispose;
}

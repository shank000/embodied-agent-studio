// This ID only counts tabs. Authentication/workspace routing still uses HttpOnly cookies.
// sessionStorage survives navigation, unlike a new UUID per document. A channel
// separates tabs cloned with the same initial sessionStorage without sharing cookies.
export function createPresenceTab({storage,random=()=>crypto.randomUUID(),Channel=globalThis.BroadcastChannel,
  lifecycle=globalThis.window,onChange=()=>{}}={}){
  if(storage===undefined){try{storage=globalThis.sessionStorage;}catch{storage=null;}}
  const key='tieract.presence-tab.v1';let id;
  try{id=storage?.getItem(key);}catch{}
  if(!/^[0-9a-f-]{36}$/i.test(id||''))id=random();
  const instance=random();let channel=null;
  const save=()=>{try{storage?.setItem(key,id);}catch{/* Private browsing may deny storage. */}};save();
  function connect(){
    if(channel||!Channel)return;
    try{
      channel=new Channel('tieract.presence-tabs.v1');
      channel.onmessage=({data})=>{
        if(data?.id!==id||data.instance===instance)return;
        if(data.type==='claim')channel.postMessage({type:'present',id,instance,to:data.instance});
        else if(data.type==='present'&&data.to===instance){
          id=random();save();channel.postMessage({type:'claim',id,instance});onChange();
        }
      };
      channel.postMessage({type:'claim',id,instance});
    }catch{channel?.close();channel=null;}
  }
  const disconnect=()=>{channel?.close();channel=null;};
  lifecycle?.addEventListener('pagehide',disconnect);
  lifecycle?.addEventListener('pageshow',connect);connect();
  return {get id(){return id;},close(){disconnect();lifecycle?.removeEventListener('pagehide',disconnect);lifecycle?.removeEventListener('pageshow',connect);}};
}

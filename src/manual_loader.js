import resourceUrl from 'virtual:manual-content-url';

// Browsers cache failed module imports by URL. Only explicit retries need a new key.
let attempt=0;
export function loadManualContent(){
  const url=attempt ? resourceUrl+(resourceUrl.includes('?')?'&':'?')+'manual-retry='+attempt : resourceUrl;
  attempt++;
  return import(/* @vite-ignore */ url);
}

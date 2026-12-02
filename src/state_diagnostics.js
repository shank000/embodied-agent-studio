// Local, bounded diagnostics only. Never include bodies, identities or credentials.
export function stateRequestId(){
  try{return validStateRequestId(globalThis.crypto?.randomUUID?.().replaceAll('-',''));}
  catch{return '';}
}
export function validStateRequestId(value){
  return typeof value==='string'&&/^[0-9a-f]{32}$/.test(value)?value:'';
}
export function stateErrorMessage(error){
  if(error?.name==='TimeoutError'||error?.message==='signal timed out')
    return '状态读取超过 10 秒，正在自动重新确认；不会重发操作。';
  return error?.message||String(error);
}
export function stateFailureKind(error){
  if(error?.name==='TimeoutError'||error?.message==='signal timed out')return 'timeout';
  if(error?.name==='AbortError')return 'aborted';
  if(error?.status)return 'http';
  if(error?.name==='TypeError')return 'transport';
  return 'invalid_response';
}
export function stateResponseTiming(response){
  const get=name=>response.headers?.get?.(name);
  const ms=value=>typeof value==='string'&&/^\d{1,8}(?:\.\d{1,3})?$/.test(value)?Math.min(86400000,Number(value)):null;
  return {responseRequestId:validStateRequestId(get('x-tieract-request-id')),
    backendHeadersMs:ms(get('x-tieract-backend-ms')),
    gatewayHeadersMs:ms(get('x-tieract-gateway-ms'))};
}

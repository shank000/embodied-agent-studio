import {registerHooks} from 'node:module';

// The browser bundles CSS imports. Node's DOM fixtures exercise the same JS modules.
registerHooks({load(url,context,nextLoad){
  if(url.endsWith('.css'))return {format:'module',shortCircuit:true,source:''};
  return nextLoad(url,context);
}});

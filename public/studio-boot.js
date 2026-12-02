// Install before stylesheet/module tags so non-bubbling resource errors are
// observed even before the body exists. This never waits for the simulator.
(() => {
  const pending = () => document.documentElement.hasAttribute('data-studio-loading');
  if (!pending()) return;
  let complete = false;
  let initialized = false;
  let requiredStyles = [];
  const loadedStyles = new Set();
  let resourceFailure = '';
  let initializationFailure = false;
  let slow = false;
  const requiredStyle = target => target?.matches?.('link[rel~="stylesheet"][href]')
    && document.head.contains(target) && !target.disabled && !target.hasAttribute('disabled')
    && !target.matches('[rel~="alternate"]')
    && (!target.media || window.matchMedia(target.media).matches);
  const render = () => {
    if (complete || !pending() || (!resourceFailure && !initializationFailure && !slow)) return;
    const message = document.querySelector('#workspace-loading-message');
    const retry = document.querySelector('#workspace-loading-retry');
    if (message) message.textContent = resourceFailure
      ? `工作台${resourceFailure}资源加载失败，可重新加载页面。`
      : initializationFailure ? '工作台初始化失败，可重新加载页面。'
      : `工作台${initialized ? '样式' : ''}加载较慢，仍在等待。可继续等待或重新加载。`;
    if (retry) retry.hidden = false;
  };
  const resourceError = event => {
    const target = event.target;
    const kind = target?.matches?.('script[type="module"][src]') ? '脚本'
      : requiredStyle(target) ? '样式' : '';
    if (!kind) return;
    resourceFailure ||= kind;
    render();
  };
  // Uncaught execution errors are window events, unlike element resource errors.
  // Do not expose exception text/URLs or suppress the browser's console report.
  const initializationError = event => {
    if (complete || initialized || !pending() || event.target !== window) return;
    initializationFailure = true;
    render();
  };
  const stopInitializationWatch = () => {
    window.removeEventListener('error', initializationError);
    window.removeEventListener('unhandledrejection', initializationError);
  };
  const reload = event => {
    if (!complete && pending() && event.target?.closest?.('#workspace-loading-retry')) window.location.reload();
  };
  const finishIfReady = () => {
    if (complete || !initialized || resourceFailure || initializationFailure || !requiredStyles.every(style => loadedStyles.has(style))) return;
    complete = true;
    window.clearTimeout(timer);
    document.removeEventListener('error', resourceError, true);
    document.removeEventListener('load', resourceLoaded, true);
    document.removeEventListener('readystatechange', render);
    document.removeEventListener('click', reload);
    const message = document.querySelector('#workspace-loading-message');
    const retry = document.querySelector('#workspace-loading-retry');
    if (message) message.textContent = '';
    if (retry) retry.hidden = true;
    document.documentElement.removeAttribute('data-studio-loading');
    window.dispatchEvent(new Event('studio:ready'));
  };
  const resourceLoaded = event => {
    if (!requiredStyle(event.target)) return;
    loadedStyles.add(event.target);
    finishIfReady();
  };
  document.addEventListener('error', resourceError, true);
  document.addEventListener('load', resourceLoaded, true);
  document.addEventListener('readystatechange', render);
  document.addEventListener('click', reload);
  window.addEventListener('error', initializationError);
  window.addEventListener('unhandledrejection', initializationError);
  const timer = window.setTimeout(() => { slow = true; render(); }, 25000);
  window.addEventListener('studio:initialized', () => {
    initialized = true;
    // Subsequent API/background errors belong to the initialized application.
    stopInitializationWatch();
    requiredStyles = [...document.head.querySelectorAll('link[rel~="stylesheet"][href]')].filter(requiredStyle);
    finishIfReady();
    render();
  }, {once: true});
})();

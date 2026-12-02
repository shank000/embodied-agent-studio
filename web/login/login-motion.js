/* Decorative motion is independent of authentication and simulation state. */
(() => {
  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)');
  const sync=()=>{
    document.body.dataset.motion=reduced.matches?'paused':'running';
  };
  const visibility=()=>{document.body.dataset.pageHidden=String(document.hidden);};
  document.addEventListener('visibilitychange',visibility);reduced.addEventListener('change',sync);visibility();sync();
})();

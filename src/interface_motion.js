// Pause decorative feedback in background tabs; never invent task progress.
export function installInterfaceMotion(doc=document){
  const update=()=>doc.body.classList.toggle('motion-suspended',!!doc.hidden);
  doc.addEventListener('visibilitychange',update);update();
  return ()=>{doc.removeEventListener('visibilitychange',update);doc.body.classList.remove('motion-suspended');};
}

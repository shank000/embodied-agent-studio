// Dynamic actions have one label owner. Icons and compact text may vary,
// while accessible name and hover text always describe the current action.
export function setActionLabel(button,label,{target=button,text=label,icon}={}) {
  if(icon!==undefined){
    button.innerHTML=icon;
    button.append(button.ownerDocument.createTextNode(text));
  }else if(target.textContent!==text)target.textContent=text;
  if(button.getAttribute('aria-label')!==label)button.setAttribute('aria-label',label);
  if(button.title!==label)button.title=label;
}

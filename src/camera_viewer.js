// Inspect the existing observation images. This module never advances simulation or captures an observation.
import './camera_viewer.css';
export function initCameraViewer() {
  const panel = document.querySelector('#camera-panel'), grid = panel?.querySelector('.camera-grid');
  if (!grid || document.querySelector('#camera-viewer')) return;
  const dialog = document.createElement('dialog');
  dialog.id = 'camera-viewer'; dialog.setAttribute('aria-labelledby', 'camera-viewer-title');
  dialog.innerHTML = `<header class="camera-viewer-header"><div><h2 id="camera-viewer-title">原生相机观察</h2><p id="camera-viewer-time"></p></div><div class="camera-viewer-actions"><span id="camera-viewer-stops"></span><button type="button" data-camera-close aria-label="关闭相机预览">关闭 <kbd>Esc</kbd></button></div></header>
    <div class="camera-viewer-toolbar"><div class="camera-viewer-tabs" role="group" aria-label="选择预览相机"></div><div class="camera-viewer-zoom"><button type="button" data-camera-zoom="out" aria-label="缩小图像">−</button><output id="camera-viewer-scale" aria-label="相对适应窗口的放大倍率">100%</output><button type="button" data-camera-zoom="in" aria-label="放大图像">＋</button><button type="button" data-camera-fit>适应窗口</button></div></div>
    <div class="camera-viewer-stage" tabindex="0" aria-label="相机大图；滚轮缩放，放大后拖动查看"><img alt="" draggable="false" hidden><p class="camera-viewer-status" role="status">正在加载图像…</p></div>
    <footer class="camera-viewer-footer"><span id="camera-viewer-resolution"></span><span>← → 切换相机 / 滚轮缩放 / 放大后拖动 / 双击复位</span></footer>`;
  document.body.append(dialog);
  const $ = selector => dialog.querySelector(selector);
  const stage = $('.camera-viewer-stage'), image = stage.querySelector('img'), status = $('.camera-viewer-status');
  const tabs = $('.camera-viewer-tabs'), time = document.querySelector('#observation-time');
  let selected = null, displayedCamera = null, signature = '', tabSignature = '', opener = null, zoom = 1, x = 0, y = 0, drag = null;

  const cameras = () => panel.hidden ? [] : [...grid.querySelectorAll('img[data-camera]')].filter(img => !img.hidden && img.getAttribute('src'));
  const label = img => img.closest('figure').querySelector('figcaption span')?.textContent || img.dataset.camera || img.alt;
  function transform() {
    const fit = Math.min(stage.clientWidth / image.naturalWidth, stage.clientHeight / image.naturalHeight);
    const maxX = Number.isFinite(fit) ? Math.max(0, (image.naturalWidth * fit * zoom - stage.clientWidth) / 2) : 0;
    const maxY = Number.isFinite(fit) ? Math.max(0, (image.naturalHeight * fit * zoom - stage.clientHeight) / 2) : 0;
    x = Math.max(-maxX, Math.min(maxX, x)); y = Math.max(-maxY, Math.min(maxY, y));
    image.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
    stage.classList.toggle('is-zoomed', zoom > 1);
    $('#camera-viewer-scale').value = `${Math.round(zoom * 100)}%`;
    $('[data-camera-zoom="out"]').disabled = image.hidden || zoom <= 1;
    $('[data-camera-zoom="in"]').disabled = image.hidden || zoom >= 4;
    $('[data-camera-fit]').disabled = image.hidden;
  }
  function fit() { zoom = 1; x = y = 0; transform(); }
  function magnify(factor, point = null) {
    if (image.hidden) return;
    const previous = zoom; zoom = Math.max(1, Math.min(4, zoom * factor));
    if (point) { x = point.x - (point.x - x) * zoom / previous; y = point.y - (point.y - y) * zoom / previous; }
    transform();
  }
  function draw() {
    if (!dialog.open) return;
    const sources = cameras(), source = sources.find(img => img.dataset.camera === selected);
    if (!source) { dialog.close(); return; }
    const nextTabs = JSON.stringify(sources.map(img => [img.dataset.camera, label(img)]));
    if (nextTabs !== tabSignature) {
      tabSignature = nextTabs; tabs.replaceChildren();
      for (const [index, img] of sources.entries()) {
        const button = document.createElement('button'); button.type = 'button'; button.dataset.cameraSelect = img.dataset.camera;
        button.textContent = `${String(index + 1).padStart(2, '0')}  ${label(img)}`; button.title=`${label(img)}\n${img.dataset.camera}`; tabs.append(button);
      }
    }
    for (const button of tabs.children) button.setAttribute('aria-pressed', String(button.dataset.cameraSelect === selected));
    const next = JSON.stringify([source.src, time.textContent, label(source)]);
    if (next === signature) return;
    signature = next; image.hidden = true; status.hidden = false; status.textContent = '正在加载图像…';
    $('#camera-viewer-title').textContent = label(source);
    $('#camera-viewer-time').textContent = `${time.textContent} / 随新观察更新`;
    $('#camera-viewer-resolution').textContent = '原生观察';
    image.alt = source.alt;
    if (displayedCamera !== selected) fit();
    displayedCamera = selected; image.src = source.src;
  }
  function sync() {
    for (const img of grid.querySelectorAll('img')) {
      const box = img.parentElement, valid = !img.hidden && !!img.getAttribute('src');
      const loaded = valid && img.complete && img.naturalWidth > 0;
      if (loaded && img.naturalHeight > 0) {
        box.style.setProperty('--camera-aspect', `${img.naturalWidth} / ${img.naturalHeight}`);
        img.closest('figure').style.setProperty('--camera-ratio', String(img.naturalWidth / img.naturalHeight));
      }
      box.classList.add('camera-inspect-target'); box.setAttribute('role', 'button'); box.setAttribute('aria-haspopup', 'dialog');
      box.setAttribute('aria-label', `放大查看${label(img)}`); box.setAttribute('aria-disabled', String(!loaded)); box.tabIndex = loaded ? 0 : -1;
      box.classList.toggle('camera-image-error', valid && img.complete && !img.naturalWidth);
      let hint = box.querySelector('.camera-open-hint');
      if (!hint) { hint = document.createElement('span'); hint.className = 'camera-open-hint'; hint.setAttribute('aria-hidden', 'true'); box.append(hint); }
      const message = loaded ? '↗' : valid && img.complete ? '图像不可用 / 请更新观察' : valid ? '图像加载中…' : '尚未取得当前相机观察，暂不能放大';
      if (hint.textContent !== message) hint.textContent = message;
      box.title = loaded ? `${label(img)} / 点击放大查看` : message;
      box.setAttribute('aria-label',loaded ? `放大查看${label(img)}` : `${label(img)}：${message}`);
    }
    draw();
  }
  function open(box) {
    const img = box.querySelector('img');
    if (!img || img.hidden || !img.complete || !img.naturalWidth || panel.hidden) return;
    opener = box; selected = img.dataset.camera; signature = ''; dialog.showModal(); draw();
  }
  grid.addEventListener('click', event => { const box = event.target.closest('.camera-inspect-target'); if (box) open(box); });
  grid.addEventListener('keydown', event => {
    if (!['Enter', ' '].includes(event.key)) return;
    const box = event.target.closest('.camera-inspect-target'); if (box) { event.preventDefault(); open(box); }
  });
  // Camera names and DOM nodes can change with the environment or Agent / policy source.
  const observer = new MutationObserver(sync);
  observer.observe(grid, {subtree:true, childList:true, attributes:true, attributeFilter:['src','hidden']});
  observer.observe(panel, {attributes:true, attributeFilter:['hidden']});
  observer.observe(time, {subtree:true, childList:true, characterData:true});
  grid.addEventListener('load', sync, true); grid.addEventListener('error', sync, true);
  image.addEventListener('load', () => { image.hidden = false; status.hidden = true; $('#camera-viewer-resolution').textContent = `${image.naturalWidth} × ${image.naturalHeight} px / 原生观察`; transform(); });
  image.addEventListener('error', () => { image.hidden = true; status.hidden = false; status.textContent = '此观察图像暂不可用，请关闭预览后更新观察。'; transform(); });
  tabs.addEventListener('click', event => { const button = event.target.closest('[data-camera-select]'); if (button) { selected = button.dataset.cameraSelect; draw(); } });
  $('[data-camera-close]').addEventListener('click', () => dialog.close());
  $('[data-camera-fit]').addEventListener('click', fit);
  $('[data-camera-zoom="in"]').addEventListener('click', () => magnify(1.25));
  $('[data-camera-zoom="out"]').addEventListener('click', () => magnify(.8));
  dialog.addEventListener('keydown', event => {
    if (['ArrowLeft', 'ArrowRight'].includes(event.key)) {
      event.preventDefault(); const sources = cameras(), index = sources.findIndex(img => img.dataset.camera === selected);
      if (sources.length) { selected = sources[(index + (event.key === 'ArrowRight' ? 1 : sources.length - 1)) % sources.length].dataset.camera; draw(); }
    } else if (['+', '=', '-', '0'].includes(event.key)) {
      event.preventDefault(); if (event.key === '0') fit(); else magnify(event.key === '-' ? .8 : 1.25);
    }
  });
  dialog.addEventListener('click', event => {
    const rect = dialog.getBoundingClientRect();
    if (event.target === dialog && (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom)) dialog.close();
  });
  dialog.addEventListener('close', () => {
    selected = null; displayedCamera = null; signature = ''; drag = null; stage.classList.remove('is-dragging'); image.removeAttribute('src');
    const target = opener?.isConnected && opener.getAttribute('aria-disabled') === 'false' ? opener : cameras().find(img => img.complete && img.naturalWidth)?.parentElement;
    target?.focus({preventScroll:true});
  });
  stage.addEventListener('wheel', event => {
    event.preventDefault(); const rect = stage.getBoundingClientRect();
    magnify(event.deltaY < 0 ? 1.15 : 1 / 1.15, {x:event.clientX - rect.left - rect.width / 2, y:event.clientY - rect.top - rect.height / 2});
  }, {passive:false});
  stage.addEventListener('dblclick', fit);
  stage.addEventListener('pointerdown', event => {
    if (event.button !== 0 || zoom <= 1 || image.hidden) return;
    event.preventDefault(); drag = {x:event.clientX, y:event.clientY, startX:x, startY:y}; stage.setPointerCapture(event.pointerId); stage.classList.add('is-dragging');
  });
  stage.addEventListener('pointermove', event => { if (drag) { x = drag.startX + event.clientX - drag.x; y = drag.startY + event.clientY - drag.y; transform(); } });
  for (const type of ['pointerup','pointercancel','lostpointercapture']) stage.addEventListener(type, event => {
    drag = null; stage.classList.remove('is-dragging'); if (stage.hasPointerCapture(event.pointerId)) stage.releasePointerCapture(event.pointerId);
  });
  new ResizeObserver(() => { if (dialog.open) transform(); }).observe(stage);
  // Reuse the original stop handlers, keeping them reachable while an image is enlarged.
  for (const id of ['agent-stop', 'policy-stop']) {
    const original = document.getElementById(id), button = document.createElement('button');
    button.type = 'button'; button.className = 'camera-viewer-stop'; button.textContent = original.textContent;
    button.addEventListener('click', () => { dialog.close(); original.click(); }); $('#camera-viewer-stops').append(button);
    const syncStop = () => { button.hidden = original.hidden || original.disabled; };
    new MutationObserver(syncStop).observe(original, {attributes:true, attributeFilter:['hidden','disabled']}); syncStop();
  }
  sync();
}

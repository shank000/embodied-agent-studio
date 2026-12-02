import {cameraDisplayLabel} from './camera_labels.js';

const escape = value => String(value ?? '').replace(/[&<>"']/g, char =>
  ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]));

function playableVideo(video) {
  if (video?.status !== 'saved' || typeof video.path !== 'string' ||
      !Number.isFinite(Number(video.frame_count)) || Number(video.frame_count) <= 0) return false;
  return !video.path.includes('\\') && video.path.split('/').every(part => part && part !== '.' && part !== '..');
}

function playableViews(items) {
  const paths = new Set();
  return (Array.isArray(items) ? items : []).filter(view => {
    if (!playableVideo(view) || paths.has(view.path)) return false;
    paths.add(view.path);
    return true;
  });
}

function observationVideo(video) {
  return video?.source === 'observation' || video?.capture_mode === 'observation';
}

function recordingViews(items, previous) {
  const views = playableViews(items);
  if (!views.length) return null;
  const primary = views.find(view => view.primary === true) ??
    views.find(view => view.path === previous?.path) ?? views[0];
  const title = views.every(observationVideo) ? '观测快照视频' : '仿真录像';
  // Keep each video linked to its backend-supplied camera ID.
  return {
    ...primary,
    display_label: views.length === 1 ? title + ' · ' + viewLabel(primary, 0) : title,
    views,
    unavailable_views: (Array.isArray(items) ? items : []).filter(view => view?.status === 'failed').length,
  };
}

export async function selectRunVideo(run, analysis, readArtifacts) {
  const video = analysis.video || run.artifacts?.video || run.video;
  const engineId = analysis.engine_id || analysis.backend?.engine_id || run.engine_id || run.backend?.engine_id;
  let artifacts = run.artifacts;
  const bundle = recordingViews(analysis.video_views, video) ?? recordingViews(artifacts?.video_views, video);
  if (bundle) return bundle;
  if (engineId !== 'libero' && engineId !== 'libero_pro') return video;

  if (artifacts?.video_native == null && playableVideo(video) && readArtifacts) {
    try { artifacts = await readArtifacts() || artifacts; } catch {}
  }
  const storedBundle = recordingViews(artifacts?.video_views, video);
  if (storedBundle) return storedBundle;
  if (playableVideo(artifacts?.video_native)) return {...artifacts.video_native, display_label: '连续仿真录像'};
  const fallback = video || artifacts?.video;
  if (playableVideo(fallback) &&
      (fallback.path === 'trajectory-full.mp4' || fallback.path === artifacts?.video_full?.path)) {
    return {...fallback, display_label: '观测快照视频'};
  }
  return fallback;
}

function viewLabel(view, index) {
  if (typeof view.label === 'string' && view.label.trim()) return view.label.trim();
  if (typeof view.camera_id !== 'string' || !view.camera_id) return '视角 ' + String(index + 1);
  const id = view.camera_id;
  const alias = {agentview: 'front', robot0_eye_in_hand: 'wrist', sideview: 'side'};
  const label = cameraDisplayLabel(Object.hasOwn(alias, id) ? alias[id] : id, id);
  return typeof label === 'string' ? label : id;
}

function artifactUrl(runId, path) {
  const segments = path.split('/').map(encodeURIComponent).join('/');
  return '/api/runs/' + encodeURIComponent(runId) + '/artifact/' + segments;
}

function recordingDetails(video, title) {
  const fps = Number(video.fps);
  const frames = String(Number(video.frame_count)) + ' 帧' +
    (Number.isFinite(fps) && fps > 0 ? ' / ' + fps.toFixed(0) + ' FPS' : '');
  return observationVideo(video) && title === '仿真录像' ? frames + ' · 观测快照' : frames;
}

export function runVideoMarkup(runId, video, compact = false) {
  if (!video) return '';
  if (runId && playableVideo(video)) {
    const url = artifactUrl(runId, video.path);
    const title = video.display_label || '轨迹视频';
    const views = compact ? [] : playableViews(video.views);
    const picker = views.length > 1 ? '<div class="run-video-views" role="group" aria-label="录像视角">' +
      views.map((view, index) => '<button type="button" data-video-view="' + index + '" aria-pressed="' +
        (view.path === video.path) + '">' + escape(viewLabel(view, index)) + '</button>').join('') + '</div>' : '';
    const missing = video.unavailable_views > 0 && !compact ? '<p class="run-video-unavailable">' +
      escape(video.unavailable_views) + ' 个视角录像未保存</p>' : '';
    const content = '<div class="run-video-panel' + (picker ? ' has-video-views' : '') + '"><div>' +
      '<strong>' + escape(title) + '</strong><span data-video-metadata>' + recordingDetails(video, title) + '</span>' +
      '<a class="text-button" href="' + escape(url) + '" download data-video-download>下载视频 ↗</a></div>' +
      picker + '<video controls playsinline preload="' + (compact ? 'none' : 'metadata') +
      '" src="' + escape(url) + '" aria-label="' + escape(picker ? viewLabel(video, Math.max(0, views.findIndex(view => view.path === video.path))) : title) +
      '">当前浏览器无法直接播放此视频，请使用下载链接。</video>' +
      (compact ? '' : '<p class="run-video-feedback" data-video-feedback hidden role="status">该视角暂时无法播放，可尝试下载视频。</p>') +
      missing + '</div>';
    return compact ? '<details class="run-video-inline"><summary>播放轨迹视频</summary>' + content + '</details>' : content;
  }
  if (video.status === 'disabled') return compact ? '' : '<p class="video-record-note">本次未开启轨迹视频。</p>';
  const message = video.status === 'failed' ? '视频保存失败：' + (video.error || '编码器未返回视频文件。') :
    video.status === 'saved' ? '没有可用的视频帧或文件记录。' :
    video.status === 'recording' ? '正在录制轨迹视频，结束后可播放。' : '视频等待录制，结束后可播放。';
  return '<p class="video-record-note' + (video.status === 'failed' ? ' error' : '') + '">' + escape(message) + '</p>';
}

export function positionInView(currentSeconds, previous, next) {
  const offsets = [previous?.start_sim_time, next?.start_sim_time];
  if (observationVideo(previous) || observationVideo(next) || previous?.alignment_group !== next?.alignment_group) return 0;
  if (!Number.isFinite(currentSeconds) || !offsets.every(Number.isFinite) ||
      previous.dropped_intervals !== 0 || next.dropped_intervals !== 0) return 0;
  return Math.max(0, currentSeconds + offsets[0] - offsets[1]);
}

export function renderRunVideo(container, runId, video, videoViews = null) {
  if (!container) return;
  const resolved = recordingViews(videoViews ?? video?.views, video) ?? video;
  const key = JSON.stringify([runId, resolved]);
  if (container.dataset.videoKey === key) return;
  container.dataset.videoKey = key;
  container.hidden = !resolved;
  container.innerHTML = runVideoMarkup(runId, resolved);
  const player = container.querySelector('video');
  if (!player) return;
  const feedback = container.querySelector('[data-video-feedback]');
  player.addEventListener('error', () => { feedback.hidden = false; });
  player.addEventListener('loadedmetadata', () => { feedback.hidden = true; });

  const picker = container.querySelector('.run-video-views');
  if (!picker) return;
  const views = playableViews(resolved.views);
  const buttons = Array.from(picker.querySelectorAll('button'));
  const metadata = container.querySelector('[data-video-metadata]');
  const download = container.querySelector('[data-video-download]');
  let current = views.find(view => view.path === resolved.path);
  let ready;
  picker.addEventListener('click', event => {
    const button = event.target.closest('[data-video-view]');
    if (!button || !picker.contains(button)) return;
    const index = Number(button.dataset.videoView);
    const next = views[index];
    if (!next || next === current) return;
    if (ready) player.removeEventListener('loadedmetadata', ready);
    const position = positionInView(player.currentTime, current, next);
    const playing = player.paused === false && !player.ended;
    const url = artifactUrl(runId, next.path);
    const label = viewLabel(next, index);
    current = next;
    for (const item of buttons) item.setAttribute('aria-pressed', String(item === button));
    metadata.textContent = recordingDetails(next, video.display_label);
    download.setAttribute('href', url);
    download.setAttribute('aria-label', '下载视频 · ' + label);
    player.setAttribute('aria-label', label);
    feedback.hidden = true;
    if (position > 0 || playing) {
      ready = () => {
        if (position > 0 && Number.isFinite(player.duration)) player.currentTime = Math.min(position, player.duration);
        if (playing) player.play().catch(() => {});
      };
      player.addEventListener('loadedmetadata', ready, {once: true});
    } else {
      ready = undefined;
    }
    player.setAttribute('src', url);
  });
}

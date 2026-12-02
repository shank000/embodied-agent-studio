import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {dom} from './dom_fixture.mjs';

import {renderRunVideo} from '../src/run_videos.js';
import {isStopRequest} from '../src/connection_state.js';
import {routingMarkup} from '../src/task_graph.js';
import {parentPageRoute} from '../src/page_navigation.js';
import {installRouterCatalogPicker} from '../src/router_catalog_picker.js';

test('renderRunVideo accepts videoViews argument and binds multi-view switcher', () => {
  const {document} = dom('<div id="video-host"></div>');
  const host = document.getElementById('video-host');
  const views = [
    {status: 'saved', path: 'front.mp4', frame_count: 20, fps: 20, camera_id: 'front', primary: true},
    {status: 'saved', path: 'wrist.mp4', frame_count: 20, fps: 20, camera_id: 'wrist'},
  ];
  renderRunVideo(host, '20261202T050000-abcdef1234', views[0], views);
  const buttons = host.querySelectorAll('[data-video-view]');
  assert.equal(buttons.length, 2);
  assert.equal(buttons[0].getAttribute('aria-pressed'), 'true');
  assert.equal(buttons[1].getAttribute('aria-pressed'), 'false');
});

test('connection_state allows training workspace job cancel while connection is unconfirmed', () => {
  assert.equal(
    isStopRequest('/api/lab/training-workspace/projects/project-0123456789abcdef0123456789abcdef/jobs/datajob-0123456789abcdef0123456789abcdef/cancel'),
    true,
  );
});

test('routingMarkup labels auxiliary routing decisions even when probability_router is present', () => {
  const html = routingMarkup({
    request_kind: 'auxiliary_routing_decision',
    probability_router: {strategy: 'decision_model', requested_model: 'selector-1', index: 1},
  });
  assert.match(html, /路由决策调用/);
  assert.doesNotMatch(html, /模型路由 · 决策模型/);
});

test('parentPageRoute computes exact parent breadcrumbs for nested training workspace actions', () => {
  const pid = 'project-1', did = 'draft-1', jid = 'datajob-1', cid = 'collection-1';
  assert.equal(
    parentPageRoute({page: 'lab', kind: 'training', path: `projects/${pid}/drafts/${did}/train-smolvla`}),
    `lab/training/projects/${pid}/drafts/${did}`,
  );
  assert.equal(
    parentPageRoute({page: 'lab', kind: 'training', path: `projects/${pid}/jobs/${jid}/derive-policy`}),
    `lab/training/projects/${pid}/jobs/${jid}`,
  );
  assert.equal(
    parentPageRoute({page: 'lab', kind: 'training', path: `projects/${pid}/jobs/${jid}/pair-methods`}),
    `lab/training/projects/${pid}/jobs/${jid}`,
  );
  assert.equal(
    parentPageRoute({page: 'lab', kind: 'training', path: `projects/${pid}/collections/${cid}/runs/run-1`}),
    `lab/training/projects/${pid}/collections/${cid}`,
  );
});

test('router catalog picker keeps hidden controls disabled until opened and re-disables on close', async () => {
  const {document} = dom('<div id="toolbar"></div>');
  const toolbar = document.getElementById('toolbar');
  const picker = installRouterCatalogPicker(
    toolbar,
    () => [],
    () => {},
    async () => ({providers: [], models: []}),
  );
  const panel = document.querySelector('.router-directory-panel');
  assert.equal(panel.hidden, true);
  assert.equal(panel.querySelector('select').disabled, true);
  assert.equal(panel.querySelector('input').disabled, true);
  assert.equal(panel.querySelector('[data-confirm]').disabled, true);

  toolbar.querySelector('button').onclick();
  assert.equal(panel.hidden, false);
  assert.equal(panel.querySelector('input').disabled, false);

  picker.close();
  assert.equal(panel.hidden, true);
  assert.equal(panel.querySelector('select').disabled, true);
  assert.equal(panel.querySelector('input').disabled, true);
  assert.equal(panel.querySelector('[data-confirm]').disabled, true);
});

test('Wave-2 frontend logic contracts are wired across workbench, research, lab, model_api, rsi, and training workspace', async () => {
  const [mainJs, researchJs, trainingJs, labJs, editorJs, modelApiJs, rsiJs, routerJs] = await Promise.all([
    readFile(new URL('../src/main.js', import.meta.url), 'utf8'),
    readFile(new URL('../src/research.js', import.meta.url), 'utf8'),
    readFile(new URL('../src/training_workspace.js', import.meta.url), 'utf8'),
    readFile(new URL('../src/lab.js', import.meta.url), 'utf8'),
    readFile(new URL('../src/lab_method_editor.js', import.meta.url), 'utf8'),
    readFile(new URL('../src/model_api.js', import.meta.url), 'utf8'),
    readFile(new URL('../src/rsi.js', import.meta.url), 'utf8'),
    readFile(new URL('../src/model_router.js', import.meta.url), 'utf8'),
  ]);

  // Workbench explicit catalog_ref unbind + null provider on routed probe + manual observation preference
  assert.match(mainJs, /catalog_ref:workbenchCatalogRef\|\|null/);
  assert.match(mainJs, /const provider=routed\?null:rawProvider;/);
  assert.match(mainJs, /_preferAgentObservation=true/);

  // OmniGibson 30 Hz timing support + comparison card interactive renderRunVideo
  assert.match(researchJs, /\['robodojo','omnigibson'\]\.includes\(state\.backend\?\.engine_id\)/);
  assert.match(researchJs, /input\.step=repeating\?'any'/);
  assert.match(researchJs, /renderRunVideo\(slot,last\.run_id,last\.video,last\.video_views\)/);

  // Training workspace: SmolVLA base aliases, benchmark report classification, freeze cancel, supplemental preservation, polling resume
  assert.match(trainingJs, /const isSmolvlaBaseModel=value=>/);
  assert.match(trainingJs, /const isReportJob=row=>row\?\.kind==='evaluation'\|\|row\?\.kind==='benchmark'/);
  assert.match(trainingJs, /\['capture','freeze','smolvla_train'\]\.includes\(job\.kind\)/);
  assert.match(trainingJs, /!id\.startsWith\('policy-artifact-'\)/);
  assert.match(trainingJs, /if\(activeJobNeedsPoll&&pollTimer==null\)scheduleJobUpdate\(\)/);
  assert.match(trainingJs, /if\(draft\?\.source\)\{\s*next\.backend=/);

  // Lab remote submit refreshes history inside finally; router method deletes stale catalog_ref
  assert.match(labJs, /finally\{void loadJobList\(\)\.catch/);
  assert.match(editorJs, /delete a\.catalog_ref;/);

  // Model API adopt notifies workbench sidebar; RSI resets incompatible harness; model_router respects hidden picker
  assert.match(modelApiJs, /tieract:workbench-router-saved/);
  assert.match(rsiJs, /agent\.harness='workbench'/);
  assert.match(routerJs, /el\.closest\('\.router-directory-panel'\)/);
});

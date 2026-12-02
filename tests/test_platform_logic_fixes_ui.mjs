import './browser_modules.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {parseHTML} from 'linkedom';

import {isStopRequest, assertWriteAllowed, setConnectionPhase} from '../src/connection_state.js';
import {fetchRunRobotics, renderSingleRunRobotics} from '../src/robotics_charts.js';
import {compareEvaluations, evaluationSeries} from '../src/evaluation_compare.js';
import {summarizeMethods, renderLeaderboard, renderParetoView, renderFailuresView} from '../src/evaluation_compare_robotics.js';
import {initCameraGestures} from '../src/camera_gestures.js';

test('isStopRequest permits Lab, VLA, Robot Harness workbench, Repair, and cancel-wait stops during degraded state', () => {
  setConnectionPhase('timeout');
  try {
    for (const path of [
      '/api/lab/jobs/job-123/stop',
      '/api/lab/vla/jobs/vla-9/cancel',
      '/api/robot-harness/workbench/run-7/stop',
      '/api/repair/stop',
      '/api/simulators/cancel-wait',
    ]) {
      assert.equal(isStopRequest(path), true, path);
      assert.doesNotThrow(() => assertWriteAllowed(path, {method: 'POST'}));
    }
    assert.throws(() => assertWriteAllowed('/api/lab/evaluate', {method: 'POST'}));
  } finally {
    setConnectionPhase('confirmed');
  }
});

test('fetchRunRobotics does not globally disable /robotics on missing-run 404 and parses top-level /events array', async () => {
  const calls = [];
  const fetcher = async path => {
    calls.push(path);
    if (path === '/api/runs/deleted-run/robotics') {
      return {status: 404, ok: false, async json() { return {detail: '运行记录不存在'}; }};
    }
    if (path === '/api/runs/deleted-run/events?limit=200') {
      return {status: 200, ok: true, async json() { return [{event: 'ik_rejected', data: {round: 1}}, {event: 'replan_trigger', data: {round: 2}}]; }};
    }
    if (path === '/api/runs/valid-run/robotics') {
      return {status: 200, ok: true, async json() { return {schema_version: 'robotics-metrics-v1', run_id: 'valid-run'}; }};
    }
    return {status: 404, ok: false, async json() { return {detail: 'Not Found'}; }, async text() { return ''; }};
  };

  const fallback = await fetchRunRobotics('deleted-run', fetcher, undefined, {metrics: {success: false}});
  assert.equal(fallback.reliability.ik_rejections, 1);
  assert.equal(fallback.reliability.replan_count, 1);

  const valid = await fetchRunRobotics('valid-run', fetcher);
  assert.equal(valid.run_id, 'valid-run');
  assert.ok(calls.includes('/api/runs/valid-run/robotics'));
});

test('robotics & comparison charts emit zero HTML inline style attributes (strict CSP style-src self) and ignore unavailable $0 costs', () => {
  const {document} = parseHTML('<div id="single"></div><div id="cmp"></div>');
  const single = document.getElementById('single');
  renderSingleRunRobotics(single, {
    task: {success: true, q_score: 0.9},
    timing: {wall_time_s: 20, sim_time_s: 8, inference_s: 5, non_inference_s: 15, inference_share: 0.25, inference_complete: true},
    kinematics: {trajectory_frames: 10},
    safety: {},
    reliability: {},
    failure: {category: 'success', label: '验收通过', detail: 'ok'},
    series: [{t: 0, progress: 0.2, force_rms: 1.5}, {t: 0.2, progress: 0.9, force_rms: 2.1}],
  });
  // Verify CSSOM set widths cleanly without HTML-parsed style attributes in template
  const segs = single.querySelectorAll('.robotics-bar-seg');
  assert.equal(segs.length, 2);
  assert.equal(segs[0].style.width, '25.00%');
  assert.equal(segs[1].style.width, '75.00%');
  assert.ok(!readFileSync('src/robotics_charts.js', 'utf8').includes('style="width:'));
  assert.ok(!readFileSync('src/evaluation_compare_robotics.js', 'utf8').includes('style="width:'));
  assert.ok(!readFileSync('src/evaluation_compare_robotics.js', 'utf8').includes('style="background:'));

  // Unpriced run with known_amount_usd: 0 & known_amount_available: false must NOT produce $0.00 cost/success
  const digest = 'd'.repeat(64);
  const mkJob = (id, name, costObj) => {
    const mid = 'm-' + id;
    return {
      id, kind: 'evaluation', status: 'completed', display_name: name,
      frozen_plan: {catalog_hash: digest, methods: {[mid]: {name}}, spec: {method_ids: [mid], backend: 'libero', robot: 'panda', protocol: 'platform-catalog', max_steps: 30, max_sim_time_s: 60, max_wall_time_s: 300, record_video: true}},
      attempts: [
        {run_id: id + '-a', method_id: mid, scene_id: 's', task_id: 't1', name: 'T1', instruction: 'T1', seed: 1, repeat_index: 1, status: 'completed', evaluation_valid: true, success: true, elapsed_s: 10, cost: costObj, execution_runtime: {fingerprint: digest}},
      ],
    };
  };
  const jobUnpriced = mkJob('u1', 'Unpriced', {status: 'unavailable', amount_usd: null, known_amount_usd: 0.0, known_amount_available: false});
  const jobPriced = mkJob('p1', 'Priced', {status: 'complete', amount_usd: 0.05, known_amount_usd: 0.05, known_amount_available: true});
  const summaries = {};
  for (const id of ['u1-a', 'p1-a']) {
    summaries[id] = {
      run_id: id, kind: 'agent', scene_id: 's', task_id: 't1', task: 'T1', robot: 'panda', seed: 1, ended_at: '2026-12-01T00:00:00Z', status: 'verified',
      backend: {engine_id: 'libero', engine_version: '1', source_revision: 'r1', control_frame: 'world', state_schema: 'v1', action_mode: 'tcp_pose', runtime_packages: {m: '1'}, evaluator_source: 'bddl', evaluator_version: '1'},
      settings: {max_sim_time_s: 60, max_environment_steps: 30, max_rounds: 30, timeout_s: 120, action_timeout_s: 120, record_video: true, action_stall_timeout_s: 30, evaluator_stop: true, one_round: false},
      metrics: {sim_time_s: 5, evaluation: {success: true}},
      artifacts: {checkpoints: {initial: {path: 'checkpoints/initial.json', sha256: 'e'.repeat(64)}}},
    };
  }
  const report = compareEvaluations([...evaluationSeries(jobUnpriced), ...evaluationSeries(jobPriced)], {summaries});
  const rows = summarizeMethods(report);
  assert.equal(rows[0].costPerSuccess, null);
  assert.equal(rows[1].costPerSuccess, 0.05);

  const cmp = document.getElementById('cmp');
  cmp.append(renderLeaderboard(document, report, rows), renderParetoView(document, report, rows), renderFailuresView(document, report, rows, {}));
  assert.equal(cmp.querySelector('.eval-compare-sr-fill').style.width, '100.0%');
});

test('camera gestures use inline SVG icons (no CSP-blocked data: URI masks) and workspace_session preserves deep links', () => {
  const {document} = parseHTML('<div id="tb"></div><img id="sim-frame">');
  initCameraGestures({frame: document.getElementById('sim-frame'), toolbar: document.getElementById('tb'), enabled: () => true, onMove: () => {}});
  assert.equal(document.querySelectorAll('#tb .camera-mode-svg').length, 2);
  assert.ok(!readFileSync('src/camera_gestures.css', 'utf8').includes('data:image/svg+xml'));
  assert.match(readFileSync('src/workspace_session.js', 'utf8'), /parts\.length===1/);
  assert.match(readFileSync('src/subtask_routing_ui.js', 'utf8'), /if \(badge\)/);
});

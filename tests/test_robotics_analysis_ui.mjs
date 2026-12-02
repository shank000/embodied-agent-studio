import assert from 'node:assert/strict';
import test from 'node:test';
import {parseHTML} from 'linkedom';
import {dom} from './dom_fixture.mjs';
import './browser_modules.mjs';
import {
  computeRoboticsMetricsFallback,
  renderSingleRunRobotics,
  scanTrajectoryText,
} from '../src/robotics_charts.js';
import {
  buildComparisonCsv,
  buildComparisonLatex,
  mcnemarExactP,
  paretoFrontierIndices,
  summarizeMethods,
  wilsonInterval,
} from '../src/evaluation_compare_robotics.js';
import {compareEvaluations, evaluationSeries} from '../src/evaluation_compare.js';
import {createEvaluationComparison} from '../src/evaluation_compare_ui.js';
const {createEvaluationResults} = await import('../src/evaluation_results.js');

test('Wilson 95% CI, exact McNemar p-value, and Pareto frontier math are accurate', () => {
  const ci = wilsonInterval(8, 10);
  assert.ok(ci && ci.rate === 0.8 && ci.low > 0.45 && ci.low < 0.55 && ci.high > 0.92 && ci.high < 0.96);
  const zero = wilsonInterval(0, 10);
  assert.equal(zero.low, 0);
  assert.ok(zero.high > 0.25 && zero.high < 0.35);

  assert.equal(mcnemarExactP(4, 4), 1);
  assert.ok(mcnemarExactP(8, 0) < 0.01, '8 vs 0 discordant pairs must be significant (p=0.0078)');

  const optimal = paretoFrontierIndices([
    {index: 0, x: 10, y: 0.6},
    {index: 1, x: 20, y: 0.9},
    {index: 2, x: 25, y: 0.7}, // dominated by #1 (lower x, higher y)
  ]);
  assert.deepEqual([...optimal].sort(), [0, 1]);
});

test('robotics_charts parses trajectory fallback and renders overlap-free KPI cards, latency bar, and SVG switcher', () => {
  const lines = [
    JSON.stringify({time: 0.0, qpos: [0, 0], qvel: [0, 0], ctrl: [0, 0], actuator_force: [2, 1], contacts: 1, evaluation: {progress: 0.1}}),
    JSON.stringify({time: 0.1, qpos: [0.2, 0.1], qvel: [2, 1], ctrl: [0.22, 0.1], actuator_force: [9, 2], contacts: 6, evaluation: {progress: 0.6}}),
    JSON.stringify({time: 0.2, qpos: [0.4, 0.2], qvel: [2, 1], ctrl: [0.4, 0.2], actuator_force: [4, 2], contacts: 2, evaluation: {progress: 1.0, success: true}}),
  ].join('\n');

  const traj = scanTrajectoryText(lines);
  assert.equal(traj.kinematics.trajectory_frames, 3);
  assert.ok(traj.kinematics.joint_path_length_rad > 0.4);
  assert.equal(traj.safety.peak_actuator_force, 9);
  assert.equal(traj.safety.peak_contacts, 6);
  assert.equal(traj.safety.contact_spike_count, 1);

  const metrics = computeRoboticsMetricsFallback(
    {
      status: 'verified', elapsed_s: 10,
      total: {calls: 2, inference_s: 6, known_inference_s: 6},
      rounds: [{round: 1, inference_s: 2.5}, {round: 2, inference_s: 3.5}],
      metrics: {success: true, sim_time_s: 0.2, evaluation: {success: true, q_score: 0.95}},
      completion_verifications: [{accepted: false}, {accepted: true}],
    },
    {},
    [{event: 'replan_trigger', data: {round: 1}}],
    lines,
  );

  const {document} = parseHTML('<section id="panel" hidden></section>');
  const panel = document.getElementById('panel');
  renderSingleRunRobotics(panel, metrics);

  assert.equal(panel.hidden, false);
  assert.equal(panel.querySelectorAll('.robotics-kpi-card').length, 8);
  assert.match(panel.querySelector('.robotics-failure-pill').textContent, /验收通过/);
  // Latency bar segments must contain ZERO text inside to prevent narrow-bar clipping
  for (const seg of panel.querySelectorAll('.robotics-bar-seg')) {
    assert.equal(seg.textContent.trim(), '');
  }
  assert.ok(panel.querySelectorAll('svg.robotics-svg').length === 2);
  // Switch dynamics channel to contacts
  const contactBtn = panel.querySelector('[data-dyn-ch="contacts"]');
  contactBtn.click();
  assert.equal(contactBtn.getAttribute('aria-pressed'), 'true');
  assert.match(panel.querySelector('[data-dyn-title]').textContent, /物理接触数量/);
});

test('batch comparison UI renders executive leaderboard, Pareto scatter, physics & failure drilldown, and CSV/LaTeX exports', () => {
  const digest = 'a'.repeat(64);
  const makeJob = (id, name, passTaskB) => {
    const methodId = 'm-' + id;
    return {
      id, kind: 'evaluation', status: 'completed', display_name: name,
      frozen_plan: {
        catalog_hash: digest,
        methods: {[methodId]: {name}},
        spec: {method_ids: [methodId], backend: 'libero', robot: 'panda', protocol: 'platform-catalog', max_steps: 30, max_sim_time_s: 60, max_wall_time_s: 300, record_video: true},
      },
      attempts: [
        {run_id: id + '-a', method_id: methodId, scene_id: 's', task_id: 't1', name: 'Task 1', instruction: 'Task 1', seed: 42, repeat_index: 1, status: 'completed', evaluation_valid: true, success: true, elapsed_s: 20, usage: {total_tokens: 1000}, usage_complete: true, cost: {amount_usd: 0.02}, execution_runtime: {fingerprint: digest}},
        {run_id: id + '-b', method_id: methodId, scene_id: 's', task_id: 't2', name: 'Task 2', instruction: 'Task 2', seed: 42, repeat_index: 1, status: 'completed', evaluation_valid: true, success: passTaskB, elapsed_s: 40, usage: {total_tokens: 2000}, usage_complete: true, cost: {amount_usd: 0.04}, execution_runtime: {fingerprint: digest}},
      ],
    };
  };
  const jobA = makeJob('b1', 'Baseline', false);
  const jobB = makeJob('b2', 'Improved', true);
  const summaries = {};
  for (const [id, task, ok] of [['b1-a', 't1', true], ['b1-b', 't2', false], ['b2-a', 't1', true], ['b2-b', 't2', true]]) {
    summaries[id] = {
      run_id: id, kind: 'agent', scene_id: 's', task_id: task, task: task === 't1' ? 'Task 1' : 'Task 2',
      robot: 'panda', seed: 42, ended_at: '2026-12-01T00:00:00Z', status: ok ? 'verified' : 'unverified',
      backend: {engine_id: 'libero', engine_version: '1', source_revision: 'r1', control_frame: 'world', state_schema: 'v1', action_mode: 'tcp_pose', runtime_packages: {m: '1'}, evaluator_source: 'bddl', evaluator_version: '1'},
      settings: {max_sim_time_s: 60, max_environment_steps: 30, max_rounds: 30, timeout_s: 120, action_timeout_s: 120, record_video: true, action_stall_timeout_s: 30, evaluator_stop: true, one_round: false},
      metrics: {sim_time_s: 12.5, evaluation: {success: ok, q_score: ok ? 1.0 : 0.45}},
      artifacts: {checkpoints: {initial: {path: 'checkpoints/initial.json', sha256: (task === 't1' ? 'b' : 'c').repeat(64)}}},
    };
  }
  const report = compareEvaluations([...evaluationSeries(jobA), ...evaluationSeries(jobB)], {summaries});
  assert.equal(report.status, 'aligned');

  const rows = summarizeMethods(report);
  assert.equal(rows[0].successRate, 0.5);
  assert.equal(rows[1].successRate, 1.0);
  assert.equal(rows[1].wins, 1);
  assert.equal(rows[1].rank, 1);

  const csv = buildComparisonCsv(report, rows);
  assert.ok(csv.startsWith('\uFEFFMethod,'));
  assert.match(csv, /Improved/);
  const tex = buildComparisonLatex(rows);
  assert.match(tex, /\\toprule/);
  assert.match(tex, /\\bottomrule/);

  const {document} = parseHTML('<div id="host"></div>');
  const host = document.getElementById('host');
  let roboticsRequested = 0;
  let openedRun = null;
  const ui = createEvaluationComparison(host, {
    onRobotics: () => { roboticsRequested++; },
    onOpenRun: id => { openedRun = id; },
  });
  ui.update({report});

  // Leaderboard renders without placing a <table> ahead of matrix
  assert.equal(host.querySelectorAll('.eval-compare-method-card').length, 2);
  assert.ok(host.querySelector('table').classList.contains('eval-compare-matrix'));

  // Pareto & stats tab
  host.querySelector('#eval-compare-tab-pareto').click();
  assert.ok(host.querySelector('#eval-compare-panel-pareto svg.robotics-svg'));
  assert.equal(host.querySelectorAll('#eval-compare-panel-pareto .eval-pareto-legend li').length, 2);

  // Physics tab triggers lazy robotics load and updates cleanly
  host.querySelector('#eval-compare-tab-physics').click();
  assert.equal(roboticsRequested, 1);
  ui.updateRobotics({
    data: {
      'b1-b': {
        timing: {sim_time_s: 15, inference_share: 0.65, effective_control_hz: 0.25},
        kinematics: {joint_path_length_rad: 4.2, smoothness_jerk_rms: 18.5},
        safety: {peak_actuator_force: 22.1, peak_contacts: 7},
        reliability: {ik_rejections: 2, replan_count: 1, self_recovered: false},
        task: {false_completion_claims: 1, q_score: 0.45},
        failure: {category: 'false_completion', label: '误报完成', detail: '模型自报完成被拒绝 1 次'},
      },
    },
  }, report);
  assert.match(host.querySelector('#eval-compare-panel-physics').textContent, /22\.1/);

  // Failures tab shows structured breakdown + clickable run link
  host.querySelector('#eval-compare-tab-failures').click();
  const failPanel = host.querySelector('#eval-compare-panel-failures');
  assert.match(failPanel.textContent, /误报完成/);
  failPanel.querySelector('.eval-compare-run-link').click();
  assert.equal(openedRun, 'b1-b');
});

test('evaluation batch list renders SR/progress and duration/cost columns and sorts by success rate', async () => {
  const {document, Event} = dom('<div id="rec"></div><div id="ana"></div>');
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => [
      {id: 'j-low', kind: 'evaluation', status: 'completed', display_name: 'Low SR', created_at: '2026-12-01T02:00:00Z', spec: {backend: 'libero'}, aggregate: {planned: 4, statuses: {completed: 4}, final_success_rate: 0.25, elapsed_s: 120, cost_known_usd: 0.5, cost_unknown_attempts: 0}},
      {id: 'j-high', kind: 'evaluation', status: 'completed', display_name: 'High SR', created_at: '2026-12-01T01:00:00Z', spec: {backend: 'libero'}, aggregate: {planned: 4, statuses: {completed: 4}, final_success_rate: 0.75, elapsed_s: 60, cost_known_usd: 0.2, cost_unknown_attempts: 0}},
    ],
  });
  try {
    const api = createEvaluationResults({recordsHost: document.getElementById('rec'), analysisHost: document.getElementById('ana')});
    await api.load(true);
    const headers = [...document.querySelectorAll('#rec thead th')].map(n => n.textContent);
    assert.ok(headers.includes('成功率 / 进度') && headers.includes('耗时 / 费用'));
    const sort = document.querySelector('[data-batch-sort]');
    sort.value = 'sr_desc';
    sort.dispatchEvent(new Event('change'));
    const firstRowName = document.querySelector('#rec tbody tr .eval-batch-identity a').textContent;
    assert.equal(firstRowName, 'High SR');
  } finally {
    globalThis.fetch = prevFetch;
  }
});

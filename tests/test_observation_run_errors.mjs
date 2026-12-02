import assert from 'node:assert/strict';
import test from 'node:test';
import {parseHTML} from 'linkedom';
import {compareEvaluations, evaluationSeries} from '../src/evaluation_compare.js';
import {createEvaluationComparison} from '../src/evaluation_compare_ui.js';

function threeBatches() {
  const error = '上游 Chat Completions 返回 HTTP 400。';
  const summaries = {}, roundsByRun = {};
  const series = [100000, 1000000, 10000000].flatMap((limit, index) => {
    const registration = String(index + 1).repeat(64);
    const method = 'method-' + index;
    const attempts = ['basket', 'stove'].map(task => {
      const failed = index === 2 && task === 'basket';
      const run = task + '-' + index;
      summaries[run] = {
        run_id: run, kind: 'agent', harness_mode: 'autonomous', task, task_id: task,
        scene_id: 'libero_10', robot: 'panda', seed: 42, ended_at: '2026-11-27T05:14:12Z',
        status: failed ? 'error' : 'verified', message: failed ? error : '',
        backend: {engine_id: 'libero', engine_version: '1', source_revision: 'one',
          control_frame: 'world', state_schema: 'v1', runtime_packages: {mujoco: '3'},
          action_mode: 'tcp_pose', evaluator_source: 'bddl', evaluator_version: '1'},
        settings: {max_rounds: limit, max_environment_steps: limit, max_sim_time_s: 3600,
          timeout_s: 600, action_timeout_s: 600, record_video: true,
          action_stall_timeout_s: 45, evaluator_stop: true, one_round: false},
        metrics: {sim_time_s: 36.95, evaluation: {success: !failed}},
        artifacts: {checkpoints: {initial: {path: 'checkpoints/initial.json',
          sha256: (task === 'basket' ? 'a' : 'b').repeat(64)}}},
      };
      roundsByRun[run] = {run_id: run, active: false, issues: [],
        index: [{round: 1}, {round: 2}]};
      return {run_id: run, method_id: method, scene_id: 'libero_10', task_id: task,
        name: task, instruction: task, seed: 42, repeat_index: 1, round: 2,
        status: failed ? 'failed' : 'completed', evaluation_valid: true,
        success: failed ? null : true, error: failed ? error : null, elapsed_s: 30,
        usage: {total_tokens: 140}, usage_complete: true,
        execution_runtime: {fingerprint: registration}};
    });
    return evaluationSeries({id: 'batch-' + index, kind: 'evaluation', status: 'completed', attempts,
      frozen_plan: {catalog_hash: registration, methods: {[method]: {name: method}},
        spec: {method_ids: [method], backend: 'libero', robot: 'panda', protocol: 'catalog',
          max_steps: limit, max_sim_time_s: 3600, max_wall_time_s: 3600, record_video: true}}});
  });
  return {series, summaries, roundsByRun};
}

test('three batches can be observed with an archived execution error and independent success denominators', () => {
  const {series, summaries, roundsByRun} = threeBatches();
  const strict = compareEvaluations(series, {summaries});
  assert.equal(strict.status, 'incompatible');
  assert.equal(strict.tasks.length, 0);
  assert.equal(strict.observationRunIds.length, 6);
  assert.equal(strict.observation.checkedTrials, 0);
  const report = compareEvaluations(series, {summaries, roundsByRun, scope: 'observational'});
  assert.equal(report.status, 'observational');
  assert.equal(report.observation.checkedTrials, 2);
  assert.equal(report.observation.trialsWithRunErrors, 1);
  const [basket, stove] = report.tasks;
  assert.deepEqual(basket.cells.map(cell => cell.passed), [1, 1, 0]);
  assert.deepEqual(basket.cells.map(cell => cell.successRate), [null, null, null]);
  assert.ok(stove.cells.every(cell => cell.pairedValid === 1 && cell.successRate === 1));
  const errorCell = basket.cells[2];
  assert.equal(errorCell.errors, 1);
  assert.equal(errorCell.notPassed, 0);
  assert.equal(errorCell.tokens.median, 140);
  assert.equal(errorCell.wallTimeS.median, 30);

  const {document} = parseHTML('<div id="app"></div>');
  const root = document.getElementById('app');
  let opened = 0;
  const ui = createEvaluationComparison(root, {onCompareObservation: () => opened++});
  ui.update({report: strict});
  root.querySelector('.eval-compare-observe').click();
  assert.equal(opened, 1);
  ui.update({report});
  assert.match(root.querySelector('.eval-compare-notice').textContent, /共同成功率样本 1 \/ 2 组/);
  assert.match(root.querySelector('table').textContent, /运行异常 1/);
  for (const tab of ['time', 'tokens']) {
    root.querySelector('#eval-compare-tab-' + tab).click();
    assert.match(root.querySelector('#eval-compare-panel-' + tab).textContent, /1 次运行异常，消耗统计至中断时/);
  }
});

test('a failed run cannot waive archive, environment, round-index or budget checks', () => {
  for (const [name, change] of [
    ['unconfirmed error', ({summaries}) => { summaries['basket-2'].message = ''; }],
    ['different error', ({summaries}) => { summaries['basket-2'].message = 'another termination'; }],
    ['conflicting terminal status', ({summaries}) => { summaries['basket-2'].status = 'stopped'; }],
    ['conflicting success', ({series}) => { series[2].attempts[0].success = true; }],
    ['control limit', ({series}) => { series[2].attempts[0].limit_reached = 'max_steps'; }],
    ['checkpoint mismatch', ({summaries}) => { summaries['basket-2'].artifacts.checkpoints.initial.sha256 = 'e'.repeat(64); }],
    ['runtime change', ({summaries}) => { summaries['basket-2'].backend.control_frame = 'base'; }],
    ['missing round', ({roundsByRun}) => { roundsByRun['basket-2'].index.shift(); }],
    ['smaller cap reached', ({summaries}) => { summaries['basket-0'].settings.max_rounds = 2; }],
  ]) {
    const fixture = threeBatches();
    change(fixture);
    const report = compareEvaluations(fixture.series, {...fixture, scope: 'observational'});
    assert.notEqual(report.status, 'observational', name);
    assert.deepEqual(report.tasks, [], name);
  }
});

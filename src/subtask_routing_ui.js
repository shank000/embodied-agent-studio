import stylesheet from './subtask_routing.css?url&no-inline';
import {workspaceFetch} from './connection_state.js';
const engines={};
(function exposeRoutingStudio(global) {
  'use strict';

  const strategies = Object.freeze({ hybrid: '混合决策', rules: '规则优先', model: '模型决策', fixed: '固定目标', weighted: '概率抽样' });
  const roles = Object.freeze({ worker: '子模型', router: '路由决策模型', both: '双角色' });
  const kinds = Object.freeze({ LLM: 'LLM', VLM: 'VLM', VLA: 'VLA', Policy: 'Policy', Heuristic: 'Heuristic' });
  const fields = Object.freeze({ environment: '场景', taskType: '任务类型', modality: '输入模态', complexity: '任务复杂度', confidence: '输入置信度', instruction: '任务指令' });
  const operators = Object.freeze({ eq: '等于', neq: '不等于', gte: '大于或等于', lte: '小于或等于', contains: '包含' });
  const numericFields = new Set(['complexity', 'confidence']);
  const textOperators = new Set(['eq', 'neq', 'contains']);
  const numericOperators = new Set(['eq', 'neq', 'gte', 'lte']);
  const secretKeys = new Set(['apikey', 'token', 'accesstoken', 'refreshtoken', 'authtoken', 'secret', 'clientsecret', 'authorization', 'password', 'credentials', 'privatekey', 'bearer']);
  const validId = /^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/;
  let nextId = 0;

  function uniqueId(prefix) {
    const uuid = global.crypto?.randomUUID?.();
    return `${prefix}-${uuid ?? `${Date.now().toString(36)}-${(++nextId).toString(36)}`}`;
  }

  function newModel(overrides = {}) {
    return {
      id: uniqueId('model'),
      name: '新模型',
      enabled: true,
      role: 'worker',
      kind: 'LLM',
      provider: 'compatible',
      model: '',
      endpoint: '',
      capabilities: ['text'],
      priority: 50,
      temperature: 0.2,
      maxTokens: 4096,
      timeoutMs: 30000,
      estimatedLatencyMs: 1000,
      estimatedCost: 0,
      params: {},
      ...overrides,
    };
  }

  function newRule(targetId = '') {
    return { id: uniqueId('rule'), name: '新规则', enabled: true, field: 'taskType', operator: 'eq', value: 'manipulation', targetId };
  }

  function createDefault() {
    return {
      schemaVersion: 1,
      name: '具身任务路由方案',
      router: {
        strategy: 'hybrid',
        modelId: 'router-qwen',
        defaultModelId: 'qwen-flash',
        threshold: 0.7,
        temperature: 0,
        maxTokens: 256,
        timeoutMs: 3000,
        prompt: '根据仿真场景、任务类型和输入模态，从候选子模型中选择一项。输出 model_id、confidence 和 reason。',
        fallbackEnabled: true,
        fallbackIds: ['qwen-flash', 'gpt-astra'],
        retries: 1,
        maxLatencyMs: 4500,
        maxCost: 0.03,
        weights: { 'qwen-flash': 80, 'gpt-astra': 20 },
        seed: null,
        candidateIds: null,
        params: {},
      },
      models: [
        newModel({ id: 'router-qwen', name: 'Qwen Flash 路由器', role: 'router', model: 'Qwen3.8-Flash-Next', capabilities: ['text'], maxTokens: 512, timeoutMs: 5000, estimatedLatencyMs: 320, estimatedCost: 0.0004 }),
        newModel({ id: 'qwen-flash', name: 'Qwen Flash', kind: 'VLM', model: 'Qwen3.8-Flash-Next', capabilities: ['text', 'image', 'state'], priority: 80, estimatedLatencyMs: 850, estimatedCost: 0.0012 }),
        newModel({ id: 'gpt-astra', name: 'GPT Astra', kind: 'VLM', provider: 'openai', model: 'gpt-6-astra', capabilities: ['text', 'image', 'state'], priority: 70, estimatedLatencyMs: 2450, estimatedCost: 0.012 }),
        newModel({ id: 'smolvla', name: 'SmolVLA', kind: 'VLA', provider: 'lerobot', model: 'lerobot/smolvla_libero', capabilities: ['image', 'state', 'action'], priority: 90, maxTokens: 128, estimatedLatencyMs: 540, estimatedCost: 0, params: { action_chunk_size: 50 } }),
      ],
      rules: [
        { id: 'rule-manipulation', name: '操作任务交给动作子模型', enabled: true, field: 'taskType', operator: 'eq', value: 'manipulation', targetId: 'smolvla' },
        { id: 'rule-complexity', name: '复杂场景交给通用子模型', enabled: true, field: 'complexity', operator: 'gte', value: 0.75, targetId: 'gpt-astra' },
      ],
      params: {},
    };
  }

  function isObject(value) {
    if (value === null || typeof value !== 'object') return false;
    const prototype = Object.getPrototypeOf(value);
    return prototype === Object.prototype || prototype === null;
  }

  function isSecret(key) {
    return secretKeys.has(key.toLowerCase().replace(/[^a-z]/g, ''));
  }

  function isWorker(model) {
    return model.role === 'worker' || model.role === 'both';
  }

  function isRouter(model) {
    return model.role === 'router' || model.role === 'both';
  }

  function validate(config) {
    const errors = [];
    const add = (path, message) => errors.push({ path, message });

    function checkObject(value, path, keys) {
      if (!isObject(value)) {
        add(path, '请输入 JSON 对象。');
        return false;
      }
      for (const key of Object.keys(value)) {
        if (!keys.includes(key)) add(`${path}.${key}`, '请将自定义字段写入 params。');
      }
      return true;
    }

    function checkString(value, path, required = false) {
      if (typeof value !== 'string' || (required && !value.trim())) add(path, required ? '请输入非空文本。' : '请输入文本。');
    }

    function checkNumber(value, path, min, max = Infinity, { integer = false, nullable = false } = {}) {
      if (nullable && value === null) return;
      if (Number.isFinite(value) && value >= min && value <= max && (!integer || Number.isSafeInteger(value))) return;
      const range = Number.isFinite(max) ? `${min} 至 ${max}` : `不小于 ${min}`;
      add(path, `请输入 ${range} 的${integer ? '整数' : '数值'}。`);
    }

    function checkBoolean(value, path) {
      if (typeof value !== 'boolean') add(path, '请输入布尔值。');
    }

    function checkChoice(value, path, choices) {
      if (typeof value !== 'string' || !Object.hasOwn(choices, value)) add(path, '请选择受支持的值。');
    }

    function checkId(value, path) {
      if (typeof value !== 'string' || !validId.test(value)) add(path, 'ID 须以字母或数字开头，且只含字母、数字、点、下划线或连字符。');
    }

    function checkUrl(value, path) {
      if (typeof value !== 'string') {
        add(path, '请输入服务地址或留空。');
        return;
      }
      if (!value.trim()) return;
      let endpoint;
      try {
        endpoint = new URL(value);
      } catch {
        add(path, '请输入包含协议的服务地址。');
        return;
      }
      if (!['http:', 'https:'].includes(endpoint.protocol) || !endpoint.hostname) add(path, '服务地址须使用 HTTP 或 HTTPS。');
      if (endpoint.username || endpoint.password || [...endpoint.searchParams.keys()].some(isSecret)) add(path, '服务地址请使用不含凭据的 URL。');
    }

    function checkParams(value, path) {
      if (!isObject(value)) {
        add(path, '扩展参数须为 JSON 对象。');
        return;
      }
      const ancestors = new Set();
      function walk(entry, currentPath) {
        if (entry === null || typeof entry === 'string' || typeof entry === 'boolean' || Number.isFinite(entry)) return;
        if ((!isObject(entry) && !Array.isArray(entry)) || ancestors.has(entry) || ancestors.size >= 64) {
          add(currentPath, '扩展参数须为可序列化的 JSON 值。');
          return;
        }
        ancestors.add(entry);
        for (const [key, child] of Object.entries(entry)) {
          const childPath = `${currentPath}.${key}`;
          if (isSecret(key)) add(childPath, '请避免在导出的方案中保存访问凭据。');
          else walk(child, childPath);
        }
        ancestors.delete(entry);
      }
      walk(value, path);
    }

    if (!checkObject(config, 'config', ['schemaVersion', 'name', 'router', 'models', 'rules', 'params'])) return errors;
    if (config.schemaVersion !== 1) add('schemaVersion', '当前仅支持 schemaVersion 1。');
    checkString(config.name, 'name', true);
    checkParams(config.params, 'params');

    const modelById = new Map();
    if (!Array.isArray(config.models)) add('models', '请输入模型数组。');
    for (const [index, model] of (Array.isArray(config.models) ? config.models : []).entries()) {
      const path = `models.${index}`;
      if (!checkObject(model, path, ['id', 'name', 'enabled', 'role', 'kind', 'provider', 'model', 'endpoint', 'capabilities', 'priority', 'temperature', 'maxTokens', 'timeoutMs', 'estimatedLatencyMs', 'estimatedCost', 'params'])) continue;
      checkId(model.id, `${path}.id`);
      if (modelById.has(model.id)) add(`${path}.id`, '模型 ID 重复。');
      else modelById.set(model.id, model);
      checkString(model.name, `${path}.name`, true);
      checkBoolean(model.enabled, `${path}.enabled`);
      checkChoice(model.role, `${path}.role`, roles);
      checkChoice(model.kind, `${path}.kind`, kinds);
      checkString(model.provider, `${path}.provider`, true);
      checkString(model.model, `${path}.model`, true);
      checkUrl(model.endpoint, `${path}.endpoint`);
      if (!Array.isArray(model.capabilities) || model.capabilities.some(capability => typeof capability !== 'string' || !capability.trim())) {
        add(`${path}.capabilities`, '能力须为非空文本组成的数组。');
      } else if (new Set(model.capabilities.map(capability => capability.trim().toLowerCase())).size !== model.capabilities.length) {
        add(`${path}.capabilities`, '能力列表中存在重复项。');
      }
      checkNumber(model.priority, `${path}.priority`, 0, Infinity, { integer: true });
      checkNumber(model.temperature, `${path}.temperature`, 0, 2);
      checkNumber(model.maxTokens, `${path}.maxTokens`, 1, Infinity, { integer: true });
      checkNumber(model.timeoutMs, `${path}.timeoutMs`, 1, Infinity, { integer: true });
      checkNumber(model.estimatedLatencyMs, `${path}.estimatedLatencyMs`, 0);
      checkNumber(model.estimatedCost, `${path}.estimatedCost`, 0);
      checkParams(model.params, `${path}.params`);
    }

    function checkTarget(id, path, required, roleCheck, roleLabel) {
      if (id === '' && !required) return;
      if (typeof id !== 'string' || !id) {
        add(path, `请选择${roleLabel}。`);
        return;
      }
      const model = modelById.get(id);
      if (!model || !roleCheck(model)) add(path, `请选择有效的${roleLabel}。`);
    }

    const router = config.router;
    if (checkObject(router, 'router', ['strategy', 'modelId', 'defaultModelId', 'threshold', 'temperature', 'maxTokens', 'timeoutMs', 'prompt', 'fallbackEnabled', 'fallbackIds', 'retries', 'maxLatencyMs', 'maxCost', 'weights', 'seed', 'candidateIds', 'params'])) {
      checkChoice(router.strategy, 'router.strategy', strategies);
      const usesRouter = router.strategy === 'hybrid' || router.strategy === 'model';
      checkTarget(router.modelId, 'router.modelId', usesRouter, isRouter, '路由决策模型');
      checkTarget(router.defaultModelId, 'router.defaultModelId', router.strategy === 'fixed', isWorker, '子模型');
      checkNumber(router.threshold, 'router.threshold', 0, 1);
      checkNumber(router.temperature, 'router.temperature', 0, 2);
      checkNumber(router.maxTokens, 'router.maxTokens', 1, Infinity, { integer: true });
      checkNumber(router.timeoutMs, 'router.timeoutMs', 1, Infinity, { integer: true });
      checkString(router.prompt, 'router.prompt');
      checkBoolean(router.fallbackEnabled, 'router.fallbackEnabled');
      if (!Array.isArray(router.fallbackIds)) {
        add('router.fallbackIds', '请选择有序的回退子模型。');
      } else {
        if (router.fallbackEnabled && !router.fallbackIds.length) add('router.fallbackIds', '启用回退后请添加至少一个回退子模型。');
        if (new Set(router.fallbackIds).size !== router.fallbackIds.length) add('router.fallbackIds', '回退子模型不能重复。');
        for (const [index, id] of router.fallbackIds.entries()) checkTarget(id, `router.fallbackIds.${index}`, true, isWorker, '子模型');
      }
      checkNumber(router.retries, 'router.retries', 0, Infinity, { integer: true });
      checkNumber(router.maxLatencyMs, 'router.maxLatencyMs', 0, Infinity, { nullable: true });
      checkNumber(router.maxCost, 'router.maxCost', 0, Infinity, { nullable: true });
      if (Object.hasOwn(router, 'weights')) {
        if (!isObject(router.weights)) add('router.weights', '请输入按子模型 ID 索引的权重对象。');
        else {
          for (const [id, weight] of Object.entries(router.weights)) {
            const path = `router.weights.${id}`;
            checkTarget(id, path, true, isWorker, '子模型');
            checkNumber(weight, path, 0);
          }
        }
      }
      if (Object.hasOwn(router, 'seed')) checkNumber(router.seed, 'router.seed', 0, Number.MAX_SAFE_INTEGER, { integer: true, nullable: true });
      if (router.candidateIds != null) {
        if (!Array.isArray(router.candidateIds)) {
          add('router.candidateIds', '请选择执行模型，或使用全部候选。');
        } else {
          if (new Set(router.candidateIds).size !== router.candidateIds.length) add('router.candidateIds', '主路由候选不能重复。');
          for (const [index, id] of router.candidateIds.entries()) checkTarget(id, `router.candidateIds.${index}`, true, isWorker, '子模型');
        }
      }
      checkParams(router.params, 'router.params');
    }

    const ruleIds = new Set();
    if (!Array.isArray(config.rules)) add('rules', '请输入规则数组。');
    for (const [index, rule] of (Array.isArray(config.rules) ? config.rules : []).entries()) {
      const path = `rules.${index}`;
      if (!checkObject(rule, path, ['id', 'name', 'enabled', 'field', 'operator', 'value', 'targetId'])) continue;
      checkId(rule.id, `${path}.id`);
      if (ruleIds.has(rule.id)) add(`${path}.id`, '规则 ID 重复。');
      ruleIds.add(rule.id);
      checkString(rule.name, `${path}.name`, true);
      checkBoolean(rule.enabled, `${path}.enabled`);
      checkChoice(rule.field, `${path}.field`, fields);
      const numeric = numericFields.has(rule.field);
      const supportedOperators = numeric ? numericOperators : textOperators;
      if (!supportedOperators.has(rule.operator)) add(`${path}.operator`, '运算符与所选字段类型不匹配。');
      if (numeric) checkNumber(rule.value, `${path}.value`, 0, 1);
      else checkString(rule.value, `${path}.value`, true);
      checkTarget(rule.targetId, `${path}.targetId`, rule.enabled, isWorker, '子模型');
    }
    return errors;
  }

  function ruleMatches(rule, input) {
    const value = input[rule.field];
    if (value === undefined || (typeof value === 'string' && !value.trim())) return false;
    const numeric = numericFields.has(rule.field);
    const actual = numeric ? value : value.trim().toLowerCase();
    const expected = numeric ? rule.value : rule.value.trim().toLowerCase();
    switch (rule.operator) {
      case 'eq': return actual === expected;
      case 'neq': return actual !== expected;
      case 'gte': return actual >= expected;
      case 'lte': return actual <= expected;
      case 'contains': return actual.includes(expected);
      default: return false;
    }
  }

  function modelExampleScore(model, input) {
    const isAction = model.kind === 'VLA' || model.kind === 'Policy';
    const taskType = input.taskType?.trim().toLowerCase();
    const modality = input.modality?.trim().toLowerCase();
    const complex = (input.complexity ?? 0) >= 0.75;
    let adjustment = Math.min(model.priority, 100) / 1000 - 0.05;
    if (taskType === 'manipulation' || modality === 'action') adjustment += isAction ? 0.1 : -0.12;
    if (modality === 'image' && model.kind === 'VLM') adjustment += 0.03;
    if (complex && model.kind === 'VLM') adjustment += 0.03;
    return Math.max(0, Math.min(1, (input.confidence ?? 0.7) + adjustment));
  }

  function validateInput(input, models) {
    if (!isObject(input)) return '请提供可读取的任务输入。';
    for (const key of Object.keys(fields)) {
      if (!Object.hasOwn(input, key)) continue;
      if (numericFields.has(key)) {
        if (!Number.isFinite(input[key]) || input[key] < 0 || input[key] > 1) return `${fields[key]}须为 0 至 1 的数值。`;
      } else if (typeof input[key] !== 'string') return `${fields[key]}须为文本。`;
    }
    if (Object.hasOwn(input, 'unavailableIds') && (!Array.isArray(input.unavailableIds) || input.unavailableIds.some(id => !models.has(id)))) return '请选择有效的模拟不可用模型。';
    if (Object.hasOwn(input, 'proposedModelId') && input.proposedModelId !== '' && (!models.has(input.proposedModelId) || !isWorker(models.get(input.proposedModelId)))) return '请选择有效的模拟推荐子模型。';
    if (Object.hasOwn(input, 'seed') && (!Number.isSafeInteger(input.seed) || input.seed < 0)) return '试跑种子须为非负安全整数。';
    if (Object.hasOwn(input, 'candidateScores')) {
      if (!isObject(input.candidateScores)) return '候选评分须为 JSON 对象。';
      for (const [id, score] of Object.entries(input.candidateScores)) {
        if (!models.has(id) || !isWorker(models.get(id))) return `候选评分中的模型 ${id} 不是可用的子模型 ID。`;
        if (!Number.isFinite(score) || score < 0 || score > 1) return `模型 ${id} 的置信度须为 0 至 1 的数值。`;
      }
    }
    return '';
  }

  function seededSample(seed) {
    // SplitMix64 maps an integer seed to a reproducible value in [0, 1).
    let bits = BigInt.asUintN(64, BigInt(seed) + 0x9e3779b97f4a7c15n);
    bits = BigInt.asUintN(64, (bits ^ (bits >> 30n)) * 0xbf58476d1ce4e5b9n);
    bits = BigInt.asUintN(64, (bits ^ (bits >> 27n)) * 0x94d049bb133111ebn);
    return Number((bits ^ (bits >> 31n)) >> 11n) / 2 ** 53;
  }

  function simulate(config, input = {}) {
    const steps = [];
    const step = (title, detail, status = 'info') => steps.push({ title, detail, status });
    const result = (status, selectedId, detail, score = null) => ({ status, selectedId, steps, detail, score });
    const errors = validate(config);
    if (errors.length) {
      for (const error of errors) step(error.path, error.message, 'fail');
      return result('invalid', null, `方案有 ${errors.length} 项配置错误。`);
    }

    const models = new Map(config.models.map(model => [model.id, model]));
    const inputError = validateInput(input, models);
    if (inputError) {
      step('任务输入', inputError, 'fail');
      return result('invalid', null, inputError);
    }

    const router = config.router;
    const unavailable = new Set(input.unavailableIds ?? []);
    const modality = input.modality?.trim().toLowerCase();
    const attempted = new Set();
    const allowedCandidates = router.candidateIds == null ? null : new Set(router.candidateIds);
    step('读取任务', [input.environment, input.taskType, input.modality].filter(Boolean).join(' / ') || '使用通用任务输入');

    function rejectWorker(model) {
      if (!model.enabled) return '模型已停用';
      if (unavailable.has(model.id)) return '试跑设置为模型不可用';
      if (modality && !model.capabilities.some(capability => ['*', modality].includes(capability.trim().toLowerCase()))) return `未声明 ${modality} 输入能力`;
      if (model.estimatedLatencyMs > model.timeoutMs) return `预计时延 ${model.estimatedLatencyMs} ms 超过模型超时 ${model.timeoutMs} ms`;
      if (router.maxLatencyMs !== null && model.estimatedLatencyMs > router.maxLatencyMs) return `预计时延 ${model.estimatedLatencyMs} ms 超过预算 ${router.maxLatencyMs} ms`;
      if (router.maxCost !== null && model.estimatedCost > router.maxCost) return `预计费用 ${model.estimatedCost} USD 超过预算 ${router.maxCost} USD`;
      return '';
    }

    function attemptWorker(id, title) {
      const model = models.get(id);
      const rejection = rejectWorker(model);
      attempted.add(id);
      if (rejection) {
        step(title, `${model.name} · ${rejection}`, 'warn');
        return false;
      }
      step(title, `${model.name} · ${model.estimatedLatencyMs} ms · ${model.estimatedCost} USD（估算）`, 'pass');
      return true;
    }

    if (router.strategy === 'hybrid' || router.strategy === 'rules') {
      for (const rule of config.rules) {
        if (!rule.enabled) continue;
        if (!ruleMatches(rule, input)) {
          step(rule.name, `${fields[rule.field]} ${operators[rule.operator]} ${rule.value} · 未命中`);
          continue;
        }
        step(rule.name, `${fields[rule.field]} ${operators[rule.operator]} ${rule.value} · 命中`, 'pass');
        if (attemptWorker(rule.targetId, '采用规则目标')) return result('selected', rule.targetId, `命中规则「${rule.name}」。`);
      }
      if (!config.rules.some(rule => rule.enabled)) step('规则匹配', '当前方案没有启用的规则。');
    }

    if ((router.strategy === 'fixed' || router.strategy === 'rules') && router.defaultModelId && !attempted.has(router.defaultModelId)) {
      if (attemptWorker(router.defaultModelId, '采用默认目标')) return result('selected', router.defaultModelId, '已选用配置中的默认子模型。');
    }

    if (router.strategy === 'weighted') {
      const candidates = [];
      let maxWeight = 0;
      for (const [id, weight] of Object.entries(router.weights ?? {})) {
        if (weight === 0) continue;
        const model = models.get(id);
        if (allowedCandidates && !allowedCandidates.has(id)) {
          step('抽样候选', `${model.name} · 未列入主路由候选`, 'info');
          continue;
        }
        const rejection = rejectWorker(model);
        if (rejection) {
          attempted.add(id);
          step('抽样候选', `${model.name} · 权重 ${weight} · ${rejection}`, 'warn');
          continue;
        }
        candidates.push({ model, weight });
        maxWeight = Math.max(maxWeight, weight);
      }
      if (candidates.length) {
        const seed = input.seed ?? router.seed ?? 0;
        const sample = seededSample(seed);
        const total = candidates.reduce((sum, candidate) => sum + candidate.weight / maxWeight, 0);
        let remaining = sample * total;
        let target = candidates[candidates.length - 1];
        for (const candidate of candidates) {
          remaining -= candidate.weight / maxWeight;
          if (remaining < 0) {
            target = candidate;
            break;
          }
        }
        const probabilities = candidates.map(({ model, weight }) => `${model.name} ${(weight / maxWeight / total * 100).toFixed(1)}%`);
        step('概率抽样', `种子 ${seed} · 抽样值 ${sample.toFixed(4)} · ${probabilities.join(' / ')}`);
        attemptWorker(target.model.id, '采用抽样目标');
        return result('selected', target.model.id, '已对满足条件的正权重子模型进行概率抽样。');
      }
      step('概率抽样', '没有具备正权重且满足条件的子模型。', 'warn');
    }

    if (router.strategy === 'hybrid' || router.strategy === 'model') {
      const decisionModel = models.get(router.modelId);
      const decisionTimeout = Math.min(router.timeoutMs, decisionModel.timeoutMs);
      if (!decisionModel.enabled) {
        step('路由决策模型', `${decisionModel.name} · 模型已停用`, 'warn');
      } else if (unavailable.has(decisionModel.id)) {
        step('路由决策模型', `${decisionModel.name} · 试跑设置为模型不可用`, 'warn');
      } else if (decisionModel.estimatedLatencyMs > decisionTimeout) {
        step('路由决策模型', `${decisionModel.name} · 预计时延 ${decisionModel.estimatedLatencyMs} ms 超过超时 ${decisionTimeout} ms`, 'warn');
      } else {
        const manual = Boolean(input.proposedModelId);
        const explicitScores = Object.hasOwn(input, 'candidateScores');
        const source = manual ? '手动指定推荐' : explicitScores ? '输入候选评分' : '本地示例评分';
        step('路由决策模型', `${decisionModel.name} · ${source} · 阈值 ${router.threshold.toFixed(2)}`);
        const candidates = config.models.filter(isWorker);
        const ranked = candidates.flatMap(model => {
          if (allowedCandidates && !allowedCandidates.has(model.id)) {
            step('评分候选', `${model.name} · 未列入主路由候选`, 'info');
            return [];
          }
          if (manual) return model.id === input.proposedModelId ? [{ model, score: input.confidence ?? 0.7 }] : [];
          if (explicitScores && !Object.hasOwn(input.candidateScores, model.id)) return [];
          if (!explicitScores && !model.enabled) return [];
          const score = explicitScores ? input.candidateScores[model.id] : modelExampleScore(model, input);
          return [{ model, score }];
        }).sort((left, right) => right.score - left.score || right.model.priority - left.model.priority);
        for (const { model, score } of ranked) {
          if (score < router.threshold) {
            step('推荐子模型', `${model.name} · 置信度 ${score.toFixed(2)} 低于阈值 ${router.threshold.toFixed(2)}`, 'warn');
            continue;
          }
          if (attempted.has(model.id)) continue;
          if (attemptWorker(model.id, `采用推荐目标 · ${score.toFixed(2)}`)) return result('selected', model.id, `已采用${source}，置信度 ${score.toFixed(2)}。`, score);
        }
        if (ranked.length === 0) step('推荐子模型', '没有可供当前决策使用的候选评分。', 'warn');
      }
    }

    if (router.fallbackEnabled) {
      step('启用回退链', `按配置顺序检查 ${router.fallbackIds.length} 个回退目标。`);
      for (const id of router.fallbackIds) {
        if (attempted.has(id)) continue;
        if (attemptWorker(id, '采用回退目标')) return result('fallback', id, '主路径未选出子模型，已采用回退目标。');
      }
      step('回退结束', '回退链中没有满足条件的目标。', 'fail');
    } else {
      step('路由结束', '主路径未选出子模型，当前回退已关闭。', 'fail');
    }
    return result('blocked', null, '本次试跑未找到满足条件的子模型。');
  }

  const studio = Object.freeze({ createDefault, newModel, newRule, validate, simulate, strategies, roles, kinds, fields, operators });
  if (typeof module === 'object' && module.exports) module.exports = studio;
  else global.RoutingStudio = studio;
})(engines);

(function exposeSubtaskRouter(global) {
  'use strict';

  const types = Object.freeze({ vla: 'VLA 动作策略', agent: 'Agent', hybrid: 'Agent ＋ VLA' });
  const outcomeTypes = Object.freeze({ success: '模拟成功', blocked: '模拟执行受阻', timeout: '模拟超时', unavailable: '模拟不可用' });
  const idPattern = /^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/;
  const secretKeys = new Set(['apikey', 'token', 'accesstoken', 'refreshtoken', 'authtoken', 'secret', 'clientsecret', 'authorization', 'password', 'credentials', 'privatekey', 'bearer']);
  let nextId = 0;

  function uid(prefix) {
    return `${prefix}-${global.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${(++nextId).toString(36)}`}`;
  }

  function isObject(value) {
    if (value === null || typeof value !== 'object') return false;
    const prototype = Object.getPrototypeOf(value);
    return prototype === Object.prototype || prototype === null;
  }

  function asList(value) {
    return Array.isArray(value) ? value : [];
  }

  function normal(value) {
    return value.trim().toLowerCase();
  }

  function isAgentModel(model) {
    return (model?.role === 'worker' || model?.role === 'both') && ['LLM', 'VLM', 'Heuristic'].includes(model.kind);
  }

  function isPolicyModel(model) {
    return (model?.role === 'worker' || model?.role === 'both') && ['VLA', 'Policy'].includes(model.kind);
  }

  function desiredModel(models, preferredId, isSuitable) {
    const enabled = asList(models).filter(model => model?.enabled && isSuitable(model));
    return enabled.find(model => model.id === preferredId)?.id ?? enabled[0]?.id ?? '';
  }

  function newExecutor(type = 'vla', models = []) {
    const agent = type !== 'vla';
    const policy = type !== 'agent';
    const agentModelId = agent ? desiredModel(models, 'gpt-astra', isAgentModel) : '';
    const policyModelId = policy ? desiredModel(models, 'smolvla', isPolicyModel) : '';
    return {
      id: uid('executor'),
      name: types[type] ?? '新执行器',
      type,
      agentModelId,
      policyModelId,
      enabled: (!agent || Boolean(agentModelId)) && (!policy || Boolean(policyModelId)),
      backend: '',
      robot: '',
      actionProfile: '',
      timeoutMs: 4000,
      estimatedLatencyMs: 1000,
      estimatedCost: 0,
      params: {},
    };
  }

  function newStage(executors = []) {
    const target = asList(executors).find(executor => executor?.enabled)?.id;
    return { id: uid('stage'), name: '新子任务', match: '', primaryIds: target ? [target] : [], fallbackIds: [], confidenceThreshold: 0.65, enabled: Boolean(target), params: {} };
  }

  function defaults(models = []) {
    const executors = [
      { ...newExecutor('vla', models), id: 'executor-vla', name: 'VLA 动作控制', timeoutMs: 2200, estimatedLatencyMs: 700, estimatedCost: 0.001 },
      { ...newExecutor('agent', models), id: 'executor-agent', name: 'Agent 规划', timeoutMs: 3500, estimatedLatencyMs: 1200, estimatedCost: 0.008 },
      { ...newExecutor('hybrid', models), id: 'executor-hybrid', name: 'Agent ＋ VLA 协同', timeoutMs: 5000, estimatedLatencyMs: 1900, estimatedCost: 0.01 },
    ];
    const activeIds = new Set(executors.filter(executor => executor.enabled).map(executor => executor.id));
    const stages = [
      { id: 'stage-perceive', name: '识别与定位', match: '识别', primaryIds: ['executor-agent'], fallbackIds: ['executor-hybrid'] },
      { id: 'stage-grasp', name: '抓取物体', match: '抓取', primaryIds: ['executor-vla'], fallbackIds: ['executor-hybrid', 'executor-agent'] },
      { id: 'stage-place', name: '放置物体', match: '放置', primaryIds: ['executor-hybrid'], fallbackIds: ['executor-vla', 'executor-agent'] },
    ].map(stage => {
      stage.primaryIds = stage.primaryIds.filter(id => activeIds.has(id));
      stage.fallbackIds = stage.fallbackIds.filter(id => activeIds.has(id));
      return { ...stage, confidenceThreshold: 0.65, enabled: Boolean(stage.primaryIds.length || stage.fallbackIds.length), params: {} };
    });
    return { executors, stages, maxLatencyMs: null, maxCost: null };
  }

  function validate(config) {
    const errors = [];
    const add = (path, message) => errors.push({ path, message });

    function shape(value, path, keys) {
      if (!isObject(value)) {
        add(path, '请输入 JSON 对象。');
        return false;
      }
      for (const key of Object.keys(value)) {
        if (!keys.includes(key)) add(`${path}.${key}`, '请将扩展字段写入 params。');
      }
      return true;
    }

    function string(value, path, required = false) {
      if (typeof value !== 'string' || (required && !value.trim())) add(path, required ? '请输入非空文本。' : '请输入文本或留空。');
    }

    function number(value, path, min, max = Infinity, nullable = false, integer = false) {
      if (nullable && value === null) return;
      if (Number.isFinite(value) && value >= min && value <= max && (!integer || Number.isSafeInteger(value))) return;
      add(path, `请输入${Number.isFinite(max) ? ` ${min} 至 ${max} 的` : `不小于 ${min} 的`}${integer ? '整数' : '数值'}。`);
    }

    function boolean(value, path) {
      if (typeof value !== 'boolean') add(path, '请输入布尔值。');
    }

    function recordId(value, path, ids) {
      if (typeof value !== 'string' || !idPattern.test(value)) {
        add(path, 'ID 须以字母或数字开头，且只含字母、数字、点、下划线或连字符。');
        return;
      }
      if (ids.has(value)) add(path, 'ID 重复。');
      ids.add(value);
    }

    function params(value, path) {
      if (!isObject(value)) {
        add(path, '扩展参数须为 JSON 对象。');
        return;
      }
      const ancestors = new Set();
      function walk(entry, entryPath) {
        if (entry === null || typeof entry === 'string' || typeof entry === 'boolean' || Number.isFinite(entry)) return;
        if ((!isObject(entry) && !Array.isArray(entry)) || ancestors.has(entry) || ancestors.size >= 64) {
          add(entryPath, '扩展参数须为可序列化的 JSON 值。');
          return;
        }
        ancestors.add(entry);
        for (const [key, child] of Object.entries(entry)) {
          const childPath = `${entryPath}.${key}`;
          if (secretKeys.has(key.toLowerCase().replace(/[^a-z]/g, ''))) add(childPath, '请避免在导出的方案中保存访问凭据。');
          else walk(child, childPath);
        }
        ancestors.delete(entry);
      }
      walk(value, path);
    }

    if (!isObject(config)) return [{ path: 'config', message: '请输入路由配置对象。' }];
    if (!Object.hasOwn(config, 'subtask')) return errors;
    const settings = config.subtask;
    if (!shape(settings, 'subtask', ['executors', 'stages', 'maxLatencyMs', 'maxCost'])) return errors;
    const modelById = new Map(asList(config.models).filter(model => model?.id).map(model => [model.id, model]));
    const executorIds = new Set();
    number(settings.maxLatencyMs, 'subtask.maxLatencyMs', 0, Infinity, true, true);
    number(settings.maxCost, 'subtask.maxCost', 0, Infinity, true);
    if (!Array.isArray(settings.executors)) add('subtask.executors', '请输入执行器数组。');
    if (!Array.isArray(settings.stages)) add('subtask.stages', '请输入子任务阶段数组。');

    function binding(executor, key, path, used, isSuitable, modelType) {
      const id = executor[key];
      const fieldPath = `${path}.${key}`;
      if (typeof id !== 'string') {
        add(fieldPath, `请选择${modelType}模型或留空。`);
        return;
      }
      if (!used) return;
      if (id && !isSuitable(modelById.get(id))) add(fieldPath, `请选择模型池中具有执行角色的${modelType}模型。`);
      if (!id && executor.enabled) add(fieldPath, `请为启用的执行器绑定${modelType}模型。`);
    }

    for (const [index, executor] of asList(settings.executors).entries()) {
      const path = `subtask.executors.${index}`;
      if (!shape(executor, path, ['id', 'name', 'type', 'agentModelId', 'policyModelId', 'enabled', 'backend', 'robot', 'actionProfile', 'timeoutMs', 'estimatedLatencyMs', 'estimatedCost', 'params'])) continue;
      recordId(executor.id, `${path}.id`, executorIds);
      string(executor.name, `${path}.name`, true);
      if (typeof executor.type !== 'string' || !Object.hasOwn(types, executor.type)) add(`${path}.type`, '请选择执行器类型。');
      boolean(executor.enabled, `${path}.enabled`);
      binding(executor, 'agentModelId', path, executor.type !== 'vla', isAgentModel, ' Agent ');
      binding(executor, 'policyModelId', path, executor.type !== 'agent', isPolicyModel, ' VLA 或动作策略 ');
      for (const key of ['backend', 'robot', 'actionProfile']) string(executor[key], `${path}.${key}`);
      number(executor.timeoutMs, `${path}.timeoutMs`, 1, Infinity, false, true);
      number(executor.estimatedLatencyMs, `${path}.estimatedLatencyMs`, 0, Infinity, false, true);
      number(executor.estimatedCost, `${path}.estimatedCost`, 0);
      params(executor.params, `${path}.params`);
    }

    function sequence(list, path) {
      if (!Array.isArray(list)) {
        add(path, '请输入有序的执行器 ID 数组。');
        return;
      }
      if (new Set(list).size !== list.length) add(path, '同一个执行器不能在这条路径中重复。');
      for (const [index, id] of list.entries()) {
        if (!executorIds.has(id)) add(`${path}.${index}`, '请选择已有的执行器。');
      }
    }

    const stageIds = new Set();
    for (const [index, stage] of asList(settings.stages).entries()) {
      const path = `subtask.stages.${index}`;
      if (!shape(stage, path, ['id', 'name', 'match', 'primaryIds', 'fallbackIds', 'confidenceThreshold', 'enabled', 'params'])) continue;
      recordId(stage.id, `${path}.id`, stageIds);
      string(stage.name, `${path}.name`, true);
      string(stage.match, `${path}.match`);
      boolean(stage.enabled, `${path}.enabled`);
      sequence(stage.primaryIds, `${path}.primaryIds`);
      sequence(stage.fallbackIds, `${path}.fallbackIds`);
      if (asList(stage.primaryIds).some(id => asList(stage.fallbackIds).includes(id))) {
        add(`${path}.fallbackIds`, '同一执行方案只能配置在主执行或回退路径之一。');
      }
      if (stage.enabled && !asList(stage.primaryIds).length && !asList(stage.fallbackIds).length) add(`${path}.primaryIds`, '请为启用的阶段配置至少一位主选或回退执行器。');
      number(stage.confidenceThreshold, `${path}.confidenceThreshold`, 0, 1);
      params(stage.params, `${path}.params`);
    }
    return errors;
  }

  function validateInput(input, stages, executors) {
    if (!isObject(input)) return '请提供子任务试跑输入。';
    for (const key of ['backend', 'robot', 'actionProfile']) {
      if (Object.hasOwn(input, key) && typeof input[key] !== 'string') return `${key} 须为文本。`;
    }
    if (!Array.isArray(input.events) || !input.events.length) return '请至少输入一条子任务观测。';
    const isConfidence = value => Number.isFinite(value) && value >= 0 && value <= 1;
    for (const [index, event] of input.events.entries()) {
      const prefix = `第 ${index + 1} 条观测`;
      if (!isObject(event)) return `${prefix}须为 JSON 对象。`;
      if (event.stageId != null && typeof event.stageId !== 'string') return `${prefix}的阶段 ID 须为文本。`;
      if (event.stageId?.trim() && !stages.has(event.stageId.trim())) return `${prefix}引用了不存在的阶段 ID。`;
      if (event.observation != null && typeof event.observation !== 'string') return `${prefix}的观测须为文本。`;
      if (event.confidence != null && !isConfidence(event.confidence)) return `${prefix}的置信度须为 0 至 1 的数值。`;
      if (event.scores != null) {
        if (!isObject(event.scores)) return `${prefix}的评分须为 JSON 对象。`;
        for (const [id, score] of Object.entries(event.scores)) {
          if (!executors.has(id) || !isConfidence(score)) return `${prefix}的评分须引用已有执行器，评分范围为 0 至 1。`;
        }
      }
      if (event.outcomes != null) {
        if (!isObject(event.outcomes)) return `${prefix}的模拟结果须为 JSON 对象。`;
        for (const [id, status] of Object.entries(event.outcomes)) {
          if (!executors.has(id) || typeof status !== 'string' || !Object.hasOwn(outcomeTypes, status)) return `${prefix}含未知执行器或模拟结果。`;
        }
      }
    }
    return '';
  }

  function simulate(config, input) {
    const result = { status: 'completed', reason: '', stages: [], totals: { latencyMs: 0, cost: 0 } };
    const finish = (status, reason) => Object.assign(result, { status, reason });
    const errors = validate(config);
    if (errors.length) return finish('invalid', `${errors[0].path}：${errors[0].message}`);

    const settings = config.subtask ?? defaults(config.models);
    const executors = new Map(settings.executors.map(executor => [executor.id, executor]));
    const stages = new Map(settings.stages.map(stage => [stage.id, stage]));
    const models = new Map(asList(config.models).filter(model => model?.id).map(model => [model.id, model]));
    const badInput = validateInput(input, stages, executors);
    if (badInput) return finish('invalid', badInput);

    for (const [index, event] of input.events.entries()) {
      const observed = normal(event.observation ?? '');
      const stage = event.stageId?.trim()
        ? stages.get(event.stageId.trim())
        : settings.stages.find(candidate => candidate.enabled && normal(candidate.match) && observed.includes(normal(candidate.match)));
      const stageResult = {
        stageId: stage?.id ?? null,
        name: stage?.name ?? `第 ${index + 1} 条观测`,
        selectedId: null,
        status: 'blocked',
        reason: '',
        attempts: [],
      };
      result.stages.push(stageResult);
      if (!stage?.enabled) {
        stageResult.reason = stage ? '指定的阶段已停用。' : '当前观测没有匹配到启用的阶段。';
        return finish('blocked', stageResult.reason);
      }

      const invoked = new Set();
      for (const phase of ['primary', 'fallback']) {
        const ids = phase === 'primary' ? stage.primaryIds : stage.fallbackIds;
        for (const id of ids) {
          const executor = executors.get(id);
          const run = attempt(executor, phase, stage, event, input, settings, models, result.totals, invoked);
          stageResult.attempts.push(run.record);
          if (!run.invoked) continue;
          invoked.add(id);
          if (run.record.status === 'success') {
            stageResult.selectedId = id;
            stageResult.status = 'completed';
            stageResult.reason = phase === 'fallback' ? '主选路径未完成，回退执行器模拟成功。' : '主选执行器模拟成功。';
          }
          if (stageResult.selectedId || phase === 'primary') break;
        }
        if (stageResult.selectedId) break;
      }
      if (!stageResult.selectedId) {
        stageResult.reason = '主选与回退路径均未完成该阶段。';
        return finish('blocked', `${stageResult.name}：${stageResult.reason}`);
      }
    }
    return finish('completed', '全部输入阶段已完成离线试跑。');
  }

  function attempt(executor, phase, stage, event, input, settings, models, totals, invoked) {
    const executorId = executor.id;
    const record = (status, reason, latencyMs = 0, cost = 0) => ({ executorId, phase, status, reason, latencyMs, cost });
    const skip = (reason, status = 'skipped') => ({ record: record(status, reason), invoked: false });
    if (invoked.has(executorId)) return skip('此执行器已在当前阶段尝试过。');
    if (!executor.enabled) return skip('执行器已停用。', 'unavailable');
    const compatibility = { backend: '仿真后端', robot: '机器人', actionProfile: '动作接口' };
    for (const [key, label] of Object.entries(compatibility)) {
      const declared = normal(executor[key]);
      if (declared && declared !== normal(input[key] ?? '')) return skip(`${label}须匹配 ${executor[key]}，当前为 ${input[key]?.trim() || '未指定'}。`);
    }

    const bindings = [];
    if (executor.type !== 'vla') bindings.push(models.get(executor.agentModelId));
    if (executor.type !== 'agent') bindings.push(models.get(executor.policyModelId));
    if (bindings.some(model => !model?.enabled)) return skip('至少一个绑定模型不可用或已停用。', 'unavailable');
    const score = event.scores && Object.hasOwn(event.scores, executorId) ? event.scores[executorId] : event.confidence;
    if (phase === 'primary' && score != null && score < stage.confidenceThreshold) return skip(`置信度 ${score} 低于阶段阈值 ${stage.confidenceThreshold}。`);

    const injected = event.outcomes && Object.hasOwn(event.outcomes, executorId) ? event.outcomes[executorId] : null;
    if (injected === 'unavailable') return { record: record('unavailable', '本次试跑将执行器标记为不可用。'), invoked: true };

    const timeout = injected === 'timeout' || executor.estimatedLatencyMs > executor.timeoutMs;
    const latencyMs = timeout ? executor.timeoutMs : executor.estimatedLatencyMs;
    const nextLatency = totals.latencyMs + latencyMs;
    const nextCost = totals.cost + executor.estimatedCost;
    if (settings.maxLatencyMs !== null && nextLatency > settings.maxLatencyMs) return skip(`预计累计耗时 ${nextLatency} ms 超过回合预算 ${settings.maxLatencyMs} ms。`);
    const tolerance = Number.EPSILON * Math.max(nextCost, settings.maxCost ?? 0);
    if (settings.maxCost !== null && nextCost - settings.maxCost > tolerance) return skip(`预计累计成本 ${nextCost.toPrecision(8)} USD 超过回合预算 ${settings.maxCost} USD。`);

    totals.latencyMs = nextLatency;
    totals.cost = nextCost;
    const bindingNames = bindings.map(model => model.name || model.id).join(' ＋ ');
    let status = injected ?? 'success';
    let reason = injected ? outcomeTypes[injected] : '默认模拟成功';
    if (timeout) {
      status = 'timeout';
      reason = injected === 'timeout' ? '本次试跑注入超时' : '估算耗时超过执行器超时上限';
    }
    return { record: record(status, `${reason} · ${bindingNames}`, latencyMs, executor.estimatedCost), invoked: true };
  }

  const router = Object.freeze({ defaults, newExecutor, newStage, validate, simulate, types, outcomeTypes });
  if (typeof module === 'object' && module.exports) module.exports = router;
  else global.SubtaskRouter = router;
})(engines);

export async function installRoutingEditor(host){
const root=host.shadowRoot||host.attachShadow({mode:'open'});
const sheet=document.createElement('link');
sheet.rel='stylesheet';
sheet.href=stylesheet;
const loading=document.createElement('p');
loading.setAttribute('role','status');
loading.textContent='正在加载路由决策…';
await new Promise((resolve,reject)=>{
  sheet.addEventListener('load',resolve,{once:true});
  sheet.addEventListener('error',()=>reject(new Error('路由决策样式加载失败')),{once:true});
  root.replaceChildren(sheet,loading);
}).catch(error=>{
  root.replaceChildren(document.createElement('slot'));
  throw error;
});
loading.remove();
const template=document.createElement('template');
template.innerHTML="<div class=\"route-host\">\n<header class=\"route-head\"><div><h1>子任务路由</h1><p>为同一仿真回合的各阶段分配执行方案。</p></div>\n<div class=\"inline-actions\"><button type=\"button\" class=\"button subtle\" data-action=\"import\">导入配置</button>\n<button type=\"button\" class=\"button subtle\" data-action=\"export\">导出</button><input id=\"import-file\" type=\"file\" accept=\".json,application/json\" hidden></div></header>\n<nav aria-label=\"路由决策子页\"><ul id=\"routing-links\" class=\"route-tabs\"></ul></nav>\n<section class=\"version-box\">\n<div class=\"version-actions\"><div class=\"version-picker\"><label for=\"versions\">工作区版本</label><select id=\"versions\"><option value=\"\">当前草稿</option></select>\n<button type=\"button\" class=\"button secondary\" id=\"new-route\">新建草稿</button></div><div class=\"version-buttons\">\n<button type=\"button\" class=\"button secondary\" id=\"server-check\">校验绑定</button>\n<button type=\"button\" class=\"button primary\" id=\"server-save\">保存版本</button>\n<button type=\"button\" class=\"button secondary\" id=\"server-register\" disabled>登记为测评方法</button></div></div>\n<div class=\"version-feedback\"><span id=\"save-state\"></span><span role=\"status\" id=\"server-status\">正在读取工作区方法…</span><button type=\"button\" class=\"button subtle\" id=\"reload-catalog\" hidden>重新读取</button></div>\n</section>\n<h2 id=\"breadcrumb-view\" class=\"section-name\"></h2><div id=\"view\" tabindex=\"-1\"></div>\n</div>\n  <dialog id=\"notice\" aria-labelledby=\"notice-title\">\n    <div class=\"dialog-content\">\n      <div class=\"dialog-header\"><h2 id=\"notice-title\"></h2><form method=\"dialog\"><button class=\"button subtle\" aria-label=\"关闭\">关闭</button></form></div>\n      <div id=\"notice-body\"></div>\n      <div id=\"notice-actions\" class=\"inline-actions\"></div>\n    </div>\n  </dialog>\n  <div id=\"toast\" class=\"toast\" role=\"status\" hidden></div>\n";
root.append(template.content);
let catalog={candidates:[],versions:[]}, bindings={}, currentVersion=null, revision=0, busy=false;
let strategy='subtask', samplingSeed=0, actionsPerSegment=1, recognizerCatalogId=null, recognizerExecutorId=null;
let budgetMode='verified_total', decisionLimit=null, draftKey=null;
let unsavedDraft=null, loadedCatalog=false;
const disclosureState=new Map();

async function request(path,body){
  const res=await workspaceFetch('/api/subtask-routing/'+path,body===undefined?{}:{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const data=await res.json().catch(()=>null);
  if(!res.ok||!data){
    const d=data?.detail;
    const text=typeof d==='string'?d:Array.isArray(d)?d.slice(0,3).map(e=>[e.loc?.slice(1).join('.'),e.msg].filter(Boolean).join(' · ')).join(' / '):'路由服务当前不可用';
    throw new Error(text);
  }
  return data;
}
function syncControls(){
  byId('server-register').disabled=!currentVersion||busy;
  byId('server-save').disabled=Boolean(currentVersion)||busy||!loadedCatalog;
  byId('server-check').disabled=busy||!loadedCatalog;
  for(const id of ['new-route','versions'])byId(id).disabled=busy||!loadedCatalog;
}
function status(text, tone='neutral'){
  const element=byId('server-status');
  element.textContent=text;
  element.dataset.tone=tone;
}
function bindingControl(item){
  const items=catalog.candidates.filter(m=>m.type===item.type);
  const selected=bindings[item.id];
  const unavailable=selected&&!items.some(item=>item.id===selected);
  const choices=items.map(m=>option(m.id,m.name,selected)).join('');
  const missing=unavailable?option(selected,'已绑定的方法当前不可用',selected):'';
  const hint=items.length?'模型、环境和凭据沿用所选方法。':loadedCatalog?'当前类型暂无可用方法。':'正在读取工作区方法。';
  return `<label class="field"><span>工作区执行方法</span><select data-binding="${escape(item.id)}">${option('','选择已登记的方法',selected)}${missing}${choices}</select><small>${hint}</small></label>`;
}
function selectedRecognizer(){
  return recognizerExecutorId?'executor/'+recognizerExecutorId:(recognizerCatalogId||'');
}
function selectRecognizer(value){
  const executor=value.startsWith('executor/')?value.slice('executor/'.length):null;
  const method=executor&&catalog.candidates.find(c=>c.id===bindings[executor]&&c.can_recognize);
  const source=method?{...method.agent,name:method.name,id:method.id}:(catalog.recognizers||[]).find(m=>m.id===value);
  recognizerExecutorId=method?executor:null;
  recognizerCatalogId=executor?null:(source?.id||null);
  config.router.modelId='';
  if(!source)return;
  const id='catalog-'+source.id;
  let model=lookup(id);
  const identity={provider:source.provider,model:source.model,endpoint:source.endpoint};
  if(!model){
    model=engine.newModel({id,name:source.name,role:'router',kind:'VLM',...identity,capabilities:['vision','text']});
    config.models.push(model);
  }else{
    Object.assign(model,identity,{enabled:true,kind:'VLM',role:'router'});
    if(!model.capabilities.includes('vision'))model.capabilities.push('vision');
  }
  config.router.modelId=id;
}
function applyBinding(executor,mid){
  const candidate=catalog.candidates.find(c=>c.id===mid&&c.type===executor.type);
  const selected=recognizerExecutorId===executor.id;
  if(!candidate){
    delete bindings[executor.id];
    Object.assign(executor,{agentModelId:'',policyModelId:'',backend:'',robot:'',actionProfile:''});
    if(selected)selectRecognizer('');
    return;
  }
  if(!bindings[executor.id] && executor.timeoutMs===4000 && candidate.suggested_segment_ms){
    executor.timeoutMs=candidate.suggested_segment_ms;
  }
  bindings[executor.id]=mid;
  executor.enabled=true;
  Object.assign(executor,candidate.profile);
  for(const [slot,key] of [['agent','agentModelId'],['policy','policyModelId']]){
    const actual=candidate[slot];if(!actual){executor[key]='';continue;}
    const kind=slot==='agent'?'VLM':'VLA';
    let m=config.models.find(m=>m.enabled&&m.kind===kind&&m.role!=='router'&&m.provider===actual.provider&&m.model===actual.model&&m.endpoint===actual.endpoint);
    if(!m){
      m=engine.newModel({kind,name:actual.model.split('/').pop(),model:actual.model,provider:actual.provider,endpoint:actual.endpoint,
        capabilities:slot==='agent'?['vision','tools']:['vision','actions']});
      config.models.push(m);
    }
    executor[key]=m.id;
  }
  if(selected)selectRecognizer(candidate.can_recognize?'executor/'+executor.id:'');
}
function pickVersion(v){
  config=clone(v.config);
  bindings=Object.fromEntries(Object.entries(v.bindings).map(([k,b])=>[k,b.method_id]));
  currentVersion=v.id;strategy=v.strategy;samplingSeed=v.samplingSeed;actionsPerSegment=v.actionsPerSegment;
  budgetMode=v.budgetMode||'verified_total';decisionLimit=v.decisionLimit??null;
  recognizerCatalogId=v.recognizer?.id||v.recognizerCatalogId||null;
  recognizerExecutorId=v.recognizer?.executor_id||v.recognizerExecutorId||null;
  executorId=config.subtask.executors[0]?.id;modelId=config.models[0]?.id;
  jsonDrafts.clear();outcome=null;scenario='normal';sample=createSample(scenario);
  byId('view').removeAttribute('data-page');
  disclosureState.clear();
  renderVersionChoices();syncControls();render();writeDraft();
}
function renderVersionChoices(){
  const versions=catalog.versions.map(v=>option(v.id,v.name+' · '+v.id.slice(6,14),currentVersion)).join('');
  const draft=option('',currentVersion&&unsavedDraft?'返回编辑草稿':currentVersion?'选择版本':'当前草稿',currentVersion);
  byId('versions').innerHTML=draft+versions;
  byId('versions').options[0].disabled=Boolean(currentVersion&&!unsavedDraft);
  byId('versions').value=currentVersion||'';
}
async function loadWorkspace(){
  try{
    catalog=await request('catalog');
    loadedCatalog=true;
    if(/^[a-f0-9]{32}$/.test(catalog.draft_scope)){
      draftKey='tieract.routing.v2.'+catalog.draft_scope;
      let draft;
      try{draft=JSON.parse(window.localStorage.getItem(draftKey));}catch{}
      if(draft&&revision===0&&draft.config?.schemaVersion===2&&draft.config.router&&
         Array.isArray(draft.config.models)&&Array.isArray(draft.config.subtask?.executors)&&Array.isArray(draft.config.subtask?.stages)){
        unsavedDraft=draft.unsavedDraft||null;
        const ref=draft.currentVersion;
        if(ref&&catalog.versions.some(v=>v.id===ref)){
          const frozen=await request('versions/'+ref);if(revision===0)pickVersion(frozen);
        }else{
          config=clone(draft.config);bindings=draft.bindings||{};strategy=draft.strategy||'subtask';
          samplingSeed=draft.samplingSeed||0;actionsPerSegment=draft.actionsPerSegment||1;
          recognizerCatalogId=draft.recognizerCatalogId||null;recognizerExecutorId=draft.recognizerExecutorId||null;
          budgetMode=draft.budgetMode||'verified_total';decisionLimit=draft.decisionLimit??null;executorId=config.subtask.executors[0]?.id;
          modelId=config.models[0]?.id;sample=createSample('normal');
        }
      }
    }
    renderVersionChoices();render();
    status(catalog.candidates.length+' 个已登记的候选方法');
  }catch(e){status(e.message,'error');byId('reload-catalog').hidden=false;}
  finally{syncControls();}
}
function body(){
  return {config,bindings:Object.fromEntries(config.subtask.executors.filter(e=>e.enabled&&bindings[e.id]).map(e=>[e.id,bindings[e.id]])),
    strategy,samplingSeed,actionsPerSegment,recognizerCatalogId,...(recognizerExecutorId?{recognizerExecutorId}:{}),
    ...(budgetMode==='planning_estimate'?{budgetMode}:{}),...(decisionLimit==null?{}:{decisionLimit})};
}
function draftSnapshot(){
  return clone({...body(),id:null,bindings:Object.fromEntries(Object.entries(bindings).map(([k,v])=>[k,{method_id:v}]))});
}
async function serverAction(action){
  if(busy)return;
  busy=true;syncControls();const edit=revision;
  try{
    if(action==='load'){
      const key=byId('versions').value;
      if(!key&&unsavedDraft){
        const draft=unsavedDraft;
        unsavedDraft=null;
        pickVersion(draft);
        status('已返回编辑草稿');
      }else if(key){
        status('正在读取已保存版本…');
        const version=await request('versions/'+key);
        if(revision!==edit)return;
        if(!currentVersion)unsavedDraft=draftSnapshot();
        pickVersion(version);
        status('已读取 '+version.config.name);
      }
    }else if(action==='register'){
      if(!currentVersion)return;
      const method=await request('versions/'+currentVersion+'/register',{});
      status('已登记到训练与测评 · '+method.name,'good');
    }else{
      if(!checkConfig())return;
      status(action==='check'?'正在校验工作区绑定…':'正在保存版本…');
      const output=await request(action==='check'?'validate':'versions',body());
      if(action==='save'){
        if(!catalog.versions.some(v=>v.id===output.id))catalog.versions.unshift({id:output.id,name:output.config.name});
        if(edit===revision){currentVersion=output.id;writeDraft();}
        renderVersionChoices();
      }
      if(revision===edit)status(action==='check'?'工作区绑定校验通过':'版本已保存','good');
      else status('操作已完成，当前草稿还有新的修改');
    }
  }catch(e){status(e.message,'error');}
  finally{busy=false;renderVersionChoices();syncControls();}
}
function liveOptions(){
  const selected=selectedRecognizer();
  const methods=config.subtask.executors.filter(e=>e.enabled&&catalog.candidates.some(c=>c.id===bindings[e.id]&&c.can_recognize));
  const missing=selected&&!(catalog.recognizers||[]).some(m=>m.id===selected)&&!methods.some(e=>'executor/'+e.id===selected);
  const recognition=option('','按声明顺序执行',selected)+(missing?option(selected,'已选来源暂不可用，请重新选择',selected):'')+(catalog.recognizers||[]).map(m=>option(m.id,'模型目录 · '+m.name,selected)).join('')
    +methods.map(e=>option('executor/'+e.id,'执行方案 · '+e.name,selected)).join('');
  const budgets=[['verified_total','总费用硬上限'],['planning_estimate','选路估算预算']].map(([v,t])=>option(v,t,budgetMode)).join('');
  const budgetHelp=budgetMode==='verified_total'?'设置金额后，预检会核实所有开销能否封顶。当前双 X5 缺少本地算力费率。':'每次尝试占用配置的预估金额，回退也计入。实际费用由运行回执单独统计。';
  const extra=Boolean(catalog.draft_scope);
  const decisionField=extra?'<label class="field">每回合选路次数上限<input id="live-decisions" type="number" min="1" max="100000" value="'+(decisionLimit??'')+'" placeholder="沿用回合预算"></label>':'';
  const budgetField=extra?'<label class="field">金额预算口径<select id="live-budget-mode">'+budgets+'</select><small>'+budgetHelp+'</small></label>':'';
  return `<div class="form-grid"><label class="field">实跑阶段来源<select id="live-recognizer">${recognition}</select></label>
    <label class="field">执行段选择策略<select id="live-strategy">${[['subtask','阶段主选与回退'],['seeded_random','同候选随机'],['fixed','固定分工']].map(([v,t])=>option(v,t,strategy)).join('')}</select></label>
    <label class="field">每段动作命令上限<input id="live-actions" type="number" min="1" max="1000" value="${escape(actionsPerSegment)}"></label>
    ${decisionField}${strategy==='seeded_random'?'<label class="field">策略随机种子<input id="live-seed" type="number" min="0" max="4294967295" value="'+samplingSeed+'"></label>':''}${budgetField}</div>`;
}
function attachWorkspaceControls(){
  syncControls();
  byId('reload-catalog').addEventListener('click',()=>{
    byId('reload-catalog').hidden=true;
    status('正在读取工作区方法…');
    loadWorkspace();
  });
  byId('versions').addEventListener('change',()=>serverAction('load'));
  for(const k of ['check','save','register'])byId('server-'+k).addEventListener('click',()=>serverAction(k));
  byId('new-route').addEventListener('click',()=>{
    revision++;
    unsavedDraft=null;
    const blank=load();pickVersion({config:blank,bindings:{},id:null,strategy:'subtask',samplingSeed:0,actionsPerSegment:1});
    status('已新建草稿');
  });
  root.addEventListener('change',event=>{
    const t=event.target;
    if(t.dataset.binding){applyBinding(getExecutor(t.dataset.binding),t.value);changeConfig();render();}
    if(t.id==='live-recognizer'){
      selectRecognizer(t.value);
      changeConfig();render();
    }
    if(t.id==='live-strategy'){strategy=t.value;changeConfig();render();}
    if(t.id==='live-budget-mode'){budgetMode=t.value;changeConfig();render();}
    if(t.id==='live-decisions'){decisionLimit=t.value===''?null:t.valueAsNumber;changeConfig();}
    if(t.id==='live-seed'){samplingSeed=t.valueAsNumber;changeConfig();}
    if(t.id==='live-actions'){actionsPerSegment=t.valueAsNumber;changeConfig();}
  });
}

"use strict";

const executorLabels = { vla: "VLA", agent: "Robot Use Agent", hybrid: "Agent + VLA" };
const outcomes = { success: "成功", blocked: "阻塞", timeout: "超时", unavailable: "不可用", skipped: "跳过" };
const usd = (amount) => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 6 }).format(amount);
const seconds = (ms) => `${Number((ms / 1000).toFixed(3))} s`;

function getExecutor(id) { return config.subtask.executors.find((item) => item.id === id); }
function executorName(id) { return getExecutor(id)?.name || id || "待指定"; }
function typePill(type) { return `<span class="executor-type ${escape(type)}">${escape(executorLabels[type] || type)}</span>`; }

function renderOverview() {
  const executors = config.subtask.executors.filter(item => item.enabled);
  const stages = config.subtask.stages.filter(stage => stage.enabled);
  const boundCount = executors.filter(item => bindings[item.id]).length;
  const targets = executors.slice(0, 4).map(item =>
    `<button class="flow-node worker-node" type="button" data-action="edit-executor" data-id="${escape(item.id)}"><span><strong>${escape(item.name)}</strong><small>${escape(executorLabels[item.type])}</small></span></button>`).join("");
  const graph = `<div class="flow subtask-flow" aria-label="从观测、阶段选择到执行">
    <div class="flow-column flow-source"><span class="flow-caption">观测输入</span><div class="flow-node source-node">${icon("input")}<strong>任务与画面</strong><small>当前回合观测</small></div></div>
    <span class="flow-link" aria-hidden="true"></span>
    <div class="flow-column flow-decision"><span class="flow-caption">子任务路由</span><button class="flow-node router-node" type="button" data-action="open-view" data-id="policy">${modelGlyph({},true)}<strong>阶段识别与分工</strong><small>${stages.length} 个启用阶段</small></button></div>
    <span class="flow-link split-link" aria-hidden="true"></span>
    <div class="flow-column flow-targets"><span class="flow-caption">执行方案</span>${targets || button("配置执行方案","open-view","models")}
      ${executors.length > 4 ? `<small class="more-targets">另有 ${executors.length - 4} 个方案</small>` : ""}</div></div>`;
  const source = recognizerCatalogId || recognizerExecutorId ? modelName(config.router.modelId) : "按声明顺序";
  const setup = `<div class="panel-body form-stack">${inputField("路由名称","name",config.name)}
    <dl class="settings-summary"><div><dt>阶段来源</dt><dd>${escape(source)}</dd></div>
    <div><dt>已绑定方案</dt><dd>${boundCount} / ${executors.length}</dd></div>
    <div><dt>仿真环境</dt><dd>${escape(catalog.profile_name || "RoboDojo · 双 ARX X5")}</dd></div></dl></div>`;
  let division = `<div class="panel-body route-empty"><p>添加阶段后，可以分别指定主执行方案和回退顺序。</p>${button("设置路由策略","open-view","policy")}</div>`;
  if(config.subtask.stages.length){
    const rows=config.subtask.stages.map((stage,index)=>`<tr><td><strong>${escape(stage.name || ("阶段 "+(index+1)))}</strong>${stage.enabled?"":' <span class="status-pill neutral">停用</span>'}</td>
      <td>${escape(stage.primaryIds.map(executorName).join(" → ") || "待配置")}</td>
      <td>${escape(stage.fallbackIds.map(executorName).join(" → ") || "无")}</td></tr>`).join("");
    division=`<div class="table-wrap route-division"><table><thead><tr><th scope="col">执行阶段</th><th scope="col">主执行</th><th scope="col">回退</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  return `<div class="overview-grid">${panel("路由拓扑","",graph,"","topology-panel")}
    ${panel("方案信息","",setup)}
    ${panel("阶段分工","",division,config.subtask.stages.length?button("编辑分工","open-view","policy"):"","division-panel")}</div>`;
}

function renderLibrary() {
  const tabs = `<div class="strategy-choices library-tabs" aria-label="方案配置视图">
    ${["executors", "models"].map((id) => button(id === "executors" ? "执行方案" : "底层模型", "library-tab", id, `choice${libraryTab === id ? " chosen" : ""}`, `aria-pressed="${libraryTab === id}"`)).join("")}</div>`;
  return tabs + (libraryTab === "models" ? renderModels() : renderExecutors());
}

function renderExecutors() {
  const selected = getExecutor(executorId);
  const list = `<div class="model-list">${config.subtask.executors.map((item) => `<button type="button" class="model-item${item.id === executorId ? " active" : ""}" data-action="choose-executor" data-id="${escape(item.id)}" aria-pressed="${item.id === executorId}">
    ${modelGlyph({ kind: item.type === "vla" ? "VLA" : "VLM" })}<span><strong>${escape(item.name || item.id)}</strong><small>${escape(executorLabels[item.type])}</small></span>${item.enabled ? "" : '<span class="status-pill neutral">停用</span>'}</button>`).join("")}</div>`;
  const details = selected ? renderExecutorDetails(selected) : panel("方案详情", "", '<p class="empty">添加一个执行方案以配置子任务分工。</p>');
  return `<div class="models-grid">${panel("执行方案", "配置可被子任务调用的执行单元。", `${list}<div class="panel-body inline-actions">${button("添加方案", "add-executor", "", "primary")}</div>`)}${details}</div>`;
}

function renderExecutorDetails(item) {
  const path=`subtask.executors.${config.subtask.executors.indexOf(item)}`;
  const bound=catalog.candidates.find(method=>method.id===bindings[item.id]&&method.type===item.type);
  const typeHelp={vla:"按观测生成连续动作。",agent:"由 Agent 选择并调用机器人工具。",hybrid:"由 Agent 分配子目标，策略执行动作。"};
  const connection=bound?`<dl class="binding-summary">
    ${bound.agent?`<div><dt>Agent 模型</dt><dd>${escape(bound.agent.model)}</dd></div>`:""}
    ${bound.policy?`<div><dt>VLA 策略</dt><dd>${escape(bound.policy.model)}</dd></div>`:""}
    <div><dt>动作接口</dt><dd>${escape(bound.profile.actionProfile)}</dd></div>
  </dl>`:"";
  return panel(escape(item.name || item.id),"",`<div class="panel-body form-stack">
    <div class="form-grid">${inputField("方案名称",`${path}.name`,item.name)}
      ${selectField("执行类型",`${path}.type`,entries(executorLabels),item.type,typeHelp[item.type])}
    </div>
    <div class="binding-field">${bindingControl(item)}${connection}</div>
    <div class="section-divider"><h3>执行段预算</h3></div>
    <div class="form-grid">
      ${numberField("执行段超时（毫秒）",`${path}.timeoutMs`,item.timeoutMs,1)}
      ${numberField("估算耗时（毫秒）",`${path}.estimatedLatencyMs`,item.estimatedLatencyMs)}
      ${numberField("估算单次费用（USD）",`${path}.estimatedCost`,item.estimatedCost,0,"any")}
    </div>
    ${jsonEditor("高级参数",`executor:${item.id}`,item.params,"可记录附加的执行方案元数据。")}
    <div class="inline-actions executor-actions">${toggle("启用方案",`${path}.enabled`,item.enabled)}${button("复制","duplicate-executor",item.id)}${button("删除","delete-executor",item.id,"danger")}</div>
  </div>`);
}

function renderPolicy() {
  const { router, subtask } = config;
  const usesVision = Boolean(router.modelId && (recognizerCatalogId || recognizerExecutorId));
  const stages = panel(
    "阶段与分工",
    "按执行顺序配置阶段，分别指定主选和回退方案。",
    '<div class="stage-list">' +
      (subtask.stages.map(renderStage).join("") ||
        '<p class="empty">从添加一个阶段开始。</p>') +
      '</div>',
    button("添加阶段", "add-stage", "", "primary"),
    "policy-stages"
  );
  const recognition = usesVision ? `
    <details class="policy-disclosure" data-disclosure="recognition">
      <summary>视觉识别参数</summary>
      <div class="panel-body form-stack">
        <div class="form-grid">
          ${numberField("温度", "router.temperature", router.temperature, 0, "any", { max: 2 })}
          ${numberField("最大输出 Token", "router.maxTokens", router.maxTokens, 1)}
          ${numberField("单次识别超时（ms）", "router.timeoutMs", router.timeoutMs, 1)}
        </div>
        ${textArea("阶段识别提示词", "router.prompt", router.prompt, "引导模型从现有阶段中作出选择。", 4)}
        ${jsonEditor("识别扩展参数", "router.params", router.params, "用于记录额外的识别配置。")}
      </div>
    </details>` : "";
  const budgets = panel("预算上限", "", `
    <div class="panel-body form-stack">
      ${numberField("路由墙钟上限（ms）", "subtask.maxLatencyMs", subtask.maxLatencyMs, 0, 1, {
        placeholder: "沿用测评计划预算",
        help: "与测评计划不同时，使用较短的上限。"
      })}
      ${numberField("费用额度（USD）", "subtask.maxCost", subtask.maxCost, 0, "any", {
        placeholder: "不设金额上限",
        help: "按实跑设置中选用的计价口径判断。"
      })}
      ${jsonEditor("全局扩展参数", "params", config.params, "用于记录额外的方案配置。")}
    </div>`, "", "policy-budgets");
  return `<div class="policy-grid">
    <div class="stack">${stages}</div>
    <aside class="stack policy-settings" aria-label="实跑设置">
      ${panel("实跑设置", "", `<div class="panel-body">${liveOptions()}</div>${recognition}`)}
      ${budgets}
    </aside>
  </div>`;
}

function renderStage(stage, index) {
  const path = `subtask.stages.${index}`;
  const primary = stage.primaryIds.map(executorName).join(" → ");
  const fallback = stage.fallbackIds.map(executorName).join(" → ");
  const hasExecutor = [...stage.primaryIds, ...stage.fallbackIds].some(id => getExecutor(id)?.enabled);
  const status = !stage.enabled ? "已停用" : hasExecutor ? "启用" : "待配置";
  const statusTone = stage.enabled && !hasExecutor ? "warn" : "neutral";
  const first = config.subtask.stages.length === 1 && index === 0;
  return `<details class="stage-card" data-disclosure="stage-${escape(stage.id)}"${first ? " open" : ""}>
    <summary class="stage-card-summary">
      <span class="position">${index + 1}</span>
      <span class="stage-card-labels">
        <strong>${escape(stage.name || "未命名阶段")}</strong>
        <small>主选 ${escape(primary || "待配置")} · 回退 ${escape(fallback || "无")}</small>
      </span>
      <span class="status-pill ${statusTone}">${status}</span>
    </summary>
    <div class="stage-editor">
      <div class="stage-heading">${inputField("阶段名称", `${path}.name`, stage.name)}
        <div class="inline-actions">
          ${toggle("启用", `${path}.enabled`, stage.enabled)}
          ${moveButtons("stage", index, index, config.subtask.stages.length)}
          ${button("移除", "remove-stage", index, "subtle")}
        </div>
      </div>
      <div class="form-grid">
        ${inputField("阶段识别依据", `${path}.match`, stage.match, {
          help: "实跑的视觉识别模型会读取该描述。离线试跑可用该文本匹配观察描述。"
        })}
        ${numberField("主选置信阈值", `${path}.confidenceThreshold`, stage.confidenceThreshold, 0, "any", {
          max: 1, help: "识别置信度低于阈值时，可尝试回退方案。"
        })}
      </div>
      <div class="stage-chains">
        ${chainEditor(stage, index, "primaryIds", "主选顺序")}
        ${chainEditor(stage, index, "fallbackIds", "回退顺序")}
      </div>
      ${jsonEditor("阶段扩展参数", `stage:${stage.id}`, stage.params, "用于记录额外的阶段配置。")}
    </div>
  </details>`;
}

function chainEditor(stage, index, key, title) {
  const chain = stage[key];
  const taken = new Set([...stage.primaryIds, ...stage.fallbackIds]);
  const available = config.subtask.executors.filter((item) => !taken.has(item.id));
  const group = `${index}:${key}`;
  const rows = chain.map((id, position) => {
    const choices = [getExecutor(id), ...available].filter(Boolean);
    const options = choices.map((item) => [item.id, `${item.name || item.id}${item.enabled ? "" : "（停用）"}`]);
    if (!getExecutor(id)) options.unshift([id, `失效引用 · ${id}`]);
    return `<div class="chain-row"><span class="position">${position + 1}</span>
      ${selectField("执行方案", `subtask.stages.${index}.${key}.${position}`, options, id)}
      <div class="inline-actions">${moveButtons("chain", `${group}:${position}`, position, chain.length)}${button("移除", "remove-chain", `${group}:${position}`, "subtle")}</div></div>`;
  }).join("");
  return `<div class="chain-editor"><h3 class="chain-title">${title}</h3>${rows || '<p class="help">尚未配置</p>'}
    ${button(key === "primaryIds" ? "添加主执行" : "添加回退", "add-chain", group, "secondary", available.length ? "" : "disabled")}</div>`;
}

function moveButtons(group, id, index, length) {
  return button("↑", `up-${group}`, id, "icon-button", `aria-label="上移" title="上移"${index === 0 ? " disabled" : ""}`)
    + button("↓", `down-${group}`, id, "icon-button", `aria-label="下移" title="下移"${index + 1 === length ? " disabled" : ""}`);
}

function renderReplay() {
  const result = renderResult();
  return `<div class="replay-grid">
    ${panel("轨迹输入", "按顺序回放子任务。阻塞后保留已发生的尝试，并停止后续事件。", `<div class="panel-body form-stack trajectory-input">
      <div class="preset-choices">${[["normal", "正常分工"], ["fallback", "主执行失败"], ["auto", "关键词识别"]].map(([id, label]) =>
        button(label, "preset", id, `choice${scenario === id ? " chosen" : ""}`, `aria-pressed="${scenario === id}"`)).join("")}</div>
      <div class="form-grid">
        ${inputField("仿真后端 / 套件", "sample.backend", sample.backend)}
        ${inputField("机器人 / 本体", "sample.robot", sample.robot)}
        ${inputField("动作接口标识", "sample.actionProfile", sample.actionProfile)}
      </div>
      ${sample.events.map(renderEvent).join("") || '<p class="empty">添加一个子任务事件开始。</p>'}
      <div class="inline-actions">${button("添加事件", "add-event")}${button("回放轨迹", "run", "", "primary")}</div>
    </div>`)}
    ${panel("回放结果", "路线、耗时和费用由本地输入与估算参数推演。", `<div class="panel-body" id="replay-output" aria-live="polite">${result}</div>`)}
  </div>`;
}

function renderEvent(item, index) {
  const path = `sample.events.${index}`;
  const options = [["", "根据观察识别"], ...config.subtask.stages.map((stage) => [stage.id, `${stage.name}${stage.enabled ? "" : "（停用）"}`])];
  const actions = config.subtask.executors.filter((executor) => executor.enabled);
  return `<article class="event-editor"><div class="event-heading"><h3>事件 ${index + 1}</h3><div class="inline-actions">${moveButtons("event", index, index, sample.events.length)}${button("移除", "remove-event", index, "subtle")}</div></div>
    <div class="form-grid">
      ${selectField("子任务", `${path}.stageId`, options, item.stageId)}
      ${numberField("识别置信度", `${path}.confidence`, item.confidence, 0, "any", { max: 1, placeholder: "可留空" })}
    </div>${textArea("观察描述", `${path}.observation`, item.observation, "", 2)}
    <details class="json-editor"${Object.values(item.outcomes).some((status) => status !== "success") ? " open" : ""}>
      <summary>候选评分与模拟结果</summary>
      <div class="outcome-grid">${actions.map((executor) => {
        const reference = `${index}:${executor.id}`;
        return `<div class="outcome-row"><strong>${escape(executor.name)}</strong>
          ${numberField("候选评分", `event-score:${reference}`, item.scores[executor.id], 0, "any", { max: 1, placeholder: "沿用事件置信度" })}
          ${selectField("模拟结果", `event-result:${reference}`, [["", "默认模拟成功"], ...entries(outcomes).filter(([key]) => key !== "skipped")], item.outcomes[executor.id] || "")}</div>`;
      }).join("") || '<p class="help">启用一个执行方案后即可填写。</p>'}</div>
    </details></article>`;
}

function renderResult() {
  if (!outcome) return emptyTrace("等待回放", "查看各阶段的主执行、回退尝试、失败原因与累计预算。");
  const label = { completed: "轨迹完成", blocked: "轨迹阻塞", invalid: "输入待修正" }[outcome.status];
  const completed = outcome.stages.filter((stage) => stage.status === "completed").length;
  return `<div class="result-summary ${escape(outcome.status)}">
    <span class="status-pill ${outcome.status === "completed" ? "good" : "warn"}">${label}</span><h3>${escape(outcome.reason)}</h3>
  </div><div class="replay-metrics">
    <div class="metric"><small>已完成子任务</small><strong>${completed} / ${sample.events.length}</strong></div>
    <div class="metric"><small>估算执行耗时</small><strong>${seconds(outcome.totals.latencyMs)}</strong></div>
    <div class="metric"><small>估算执行成本</small><strong>${usd(outcome.totals.cost)}</strong></div></div>
  <div class="stack">${outcome.stages.map((stage, index) => `<article class="replay-stage">
    <div class="event-heading"><h3>${index + 1}. ${escape(stage.name)}</h3><span class="status-pill ${stage.status === "completed" ? "good" : "warn"}">${stage.status === "completed" ? "完成" : "阻塞"}</span></div>
    <p class="help">${escape(stage.reason)}</p>
    <ol class="attempts">${stage.attempts.map((attempt) => `<li class="attempt-row"><div class="attempt-phase"><strong>${escape(executorName(attempt.executorId))}</strong><span class="tag">${attempt.phase === "primary" ? "主执行" : "回退"}</span><span class="status-pill ${attempt.status === "success" ? "good" : "warn"}">${escape(outcomes[attempt.status])}</span></div>
      <p class="attempt-detail">${escape(attempt.reason)} · ${seconds(attempt.latencyMs)} · ${usd(attempt.cost)}</p></li>`).join("")}</ol>
  </article>`).join("")}</div>`;
}

"use strict";

const engine = engines.RoutingStudio;
const subEngine = engines.SubtaskRouter;
const legacyStorageKey = "tieract.routing-studio.v1";
const storageKey = "tieract.routing-studio.v2";
const views = { overview: ["总览", "overview"], models: ["执行方案", "layers"], policy: ["路由策略", "route"], replay: ["离线试跑", "play"] };
const roles = { worker: "执行子模型", router: "决策模型", both: "决策与执行" };
const routerFields = ["modelId", "temperature", "maxTokens", "timeoutMs", "prompt", "params"];
const byId = (id) => root.getElementById(id);
const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const option = (value, label, current) => `<option value="${escape(value)}"${value === current ? " selected" : ""}>${escape(label)}</option>`;
const entries = Object.entries;
const icon = (name) => `<span aria-hidden="true" class="icon icon-${name}"></span>`;
const clone = (value) => JSON.parse(JSON.stringify(value));

let config = load();
let page = "overview";
let modelId = config.models[0]?.id;
let executorId = config.subtask.executors[0]?.id;
let libraryTab = "executors";
let scenario = "normal";
let sample = createSample(scenario);
let outcome = null;
let saveTimer;
let toastTimer;
const jsonDrafts = new Map();

function load(){
  const example=migrate(engine.createDefault());
  return {...example,name:"新子任务路由",models:[],router:{...example.router,modelId:""},subtask:{executors:[],stages:[],maxLatencyMs:null,maxCost:null}};
}
function hasModelDrafts(data) {
  return Array.isArray(data.models) && data.models.every((model) =>
    model && typeof model.id === "string" && Array.isArray(model.capabilities));
}

function migrate(legacy) {
  const router = Object.fromEntries(routerFields.map((key) => [key, legacy.router[key]]));
  const shipped = engine.createDefault();
  if (router.prompt === shipped.router.prompt) {
    router.prompt = "根据当前观测、任务上下文和最近反馈，识别下一步子任务。返回 stage_id、confidence 和 reason。";
  }
  const name = legacy.name === shipped.name ? "具身子任务路由方案" : legacy.name;
  return { schemaVersion: 2, name, router, models: legacy.models, subtask: subEngine.defaults(legacy.models), params: legacy.params };
}

function validateConfiguration(data) {
  if (!data || typeof data !== "object" || Array.isArray(data) || data.schemaVersion !== 2) {
    return [{ path: "schemaVersion", message: "请选择有效的 v2 子任务路由配置或 v1 模型路由配置。" }];
  }
  const issues = [];
  for (const key of Object.keys(data)) {
    if (!["schemaVersion", "name", "router", "models", "subtask", "params"].includes(key)) {
      issues.push({ path: key, message: "请将自定义字段写入扩展参数。" });
    }
  }
  if (!data.router || typeof data.router !== "object" || Array.isArray(data.router)) {
    return [...issues, { path: "router", message: "识别模型配置须为 JSON 对象。" }];
  }
  for (const key of Object.keys(data.router)) {
    if (!routerFields.includes(key)) issues.push({ path: `router.${key}`, message: "请将自定义字段写入扩展参数。" });
  }
  const base = engine.createDefault();
  const router = { ...base.router, ...Object.fromEntries(routerFields.map((key) => [key, data.router[key]])),
    strategy: "rules", defaultModelId: "", fallbackEnabled: false, fallbackIds: [], weights: {} };
  issues.push(...engine.validate({ ...base, name: data.name, models: data.models, router, rules: [], params: data.params }));
  if (!data.subtask) issues.push({ path: "subtask", message: "请提供子任务分工配置。" });
  else issues.push(...subEngine.validate(data));
  return issues;
}

function newEvent(stage) {
  return { stageId: stage?.id ?? "", observation: stage?.match || stage?.name || "", confidence: null,
    scores: Object.create(null), outcomes: Object.create(null) };
}

function createSample(preset) {
  const stages = config.subtask.stages.filter((stage) => stage.enabled);
  const events = stages.map((stage) => newEvent(stage));
  if (preset === "auto") {
    for (const event of events) event.stageId = "";
  }
  if (preset === "fallback") {
    const index = stages.findIndex((stage) => stage.primaryIds.length && stage.fallbackIds.length);
    const grasp = stages.findIndex((stage) => stage.id === "stage-grasp" && stage.primaryIds.length && stage.fallbackIds.length);
    const eventIndex = grasp < 0 ? index : grasp;
    if (eventIndex >= 0) events[eventIndex].outcomes[stages[eventIndex].primaryIds[0]] = "blocked";
  }
  const bound=config.subtask.executors.find(e=>e.enabled&&e.backend&&e.robot&&e.actionProfile);
  return { backend: bound?.backend||"sim-lab", robot: bound?.robot||"generic-arm", actionProfile: bound?.actionProfile||"joint-position", events };
}

function writeDraft(){
  clearTimeout(saveTimer);saveTimer=undefined;
  const label=byId('save-state');
  label.textContent=currentVersion?'已载入工作区版本':'编辑中的草稿';
  if(!draftKey)return;
  try{
    for(const draft of [config,unsavedDraft?.config].filter(Boolean)){
      if(validateConfiguration(draft).some(e=>/凭据|密码|密钥/.test(e.message)))return;
      for(const m of draft.models){
        if(m.endpoint){const url=new URL(m.endpoint);if(url.username||url.password||url.search||url.hash)return;}
      }
    }
    window.localStorage.setItem(draftKey,JSON.stringify({...body(),bindings,currentVersion,unsavedDraft}));
    if(!currentVersion)label.textContent='草稿已保存在此浏览器';
  }catch{if(!currentVersion)label.textContent='此浏览器未保存草稿';}
}
function changeConfig() {
  revision++;
  if(currentVersion){currentVersion=null;renderVersionChoices();}
  if(loadedCatalog&&!busy)status("");
  syncControls();
  outcome = null;
  byId("save-state").textContent = "正在保存";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(writeDraft, 180);
}

function flash(message) {
  const toast = byId("toast");
  toast.hidden = false;
  toast.textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 3300);
}

function notice(title, body, actions = "") {
  const dialog = byId("notice");
  byId("notice-title").textContent = title;
  byId("notice-body").innerHTML = body;
  byId("notice-actions").innerHTML = actions;
  if (!dialog.open) dialog.showModal();
}

function issuesDialog(title, issues) {
  const names = { router: "识别模型", models: "底层模型", subtask: "分工配置", executors: "执行方案", stages: "子任务", name: "名称", modelId: "模型", primaryIds: "主执行顺序", fallbackIds: "回退顺序", confidenceThreshold: "置信阈值", params: "扩展参数" };
  const label = (path) => path.replace(/[A-Za-z_]\w{0,}/g, (part) => names[part] || part);
  notice(title, `<ul class="issue-list">${issues.map(({ path, message }) => `<li><strong>${escape(label(path || "配置"))}</strong><span>${escape(message)}</span></li>`).join("")}</ul>`);
}

function button(label, action, id = "", classes = "secondary", attributes = "") {
  return `<button type="button" class="button ${classes}" data-action="${action}" data-id="${escape(id)}" ${attributes}>${label}</button>`;
}

function inputField(label, path, value, options = {}) {
  const { type = "text", help = "", min, max, step, placeholder } = options;
  const attr = (name, data) => data === undefined ? "" : ` ${name}="${escape(data)}"`;
  return `<label class="field"><span>${label}</span><input type="${type}" data-path="${escape(path)}"${attr("min", min)}${attr("max", max)}${attr("step", step)}${attr("placeholder", placeholder)} value="${escape(value)}">${help ? `<small>${help}</small>` : ""}</label>`;
}

function numberField(label, path, value, min = 0, step = 1, options = {}) {
  return inputField(label, path, value, { type: "number", min, step, ...options });
}

function selectField(label, path, choices, value, help = "") {
  return `<label class="field"><span>${label}</span><select data-path="${escape(path)}">${choices.map(([key, name]) => option(key, name, value)).join("")}</select>${help ? `<small>${help}</small>` : ""}</label>`;
}

function textArea(label, path, value, help = "", rows = 3) {
  return `<label class="field"><span>${label}</span><textarea rows="${rows}" data-path="${escape(path)}">${escape(value)}</textarea>${help ? `<small>${help}</small>` : ""}</label>`;
}

function toggle(label, path, value) {
  return `<label class="toggle-field"><input type="checkbox" data-path="${escape(path)}"${value ? " checked" : ""}><span class="toggle-ui"></span><span><strong>${label}</strong></span></label>`;
}

function jsonEditor(title, path, object, description) {
  const text = jsonDrafts.get(path) ?? JSON.stringify(object, null, 2);
  return `<details class="json-editor"${jsonDrafts.has(path) ? " open" : ""}><summary>${title}</summary>
    <p>${description}</p><label class="field"><span>JSON 对象</span><textarea class="code" rows="5" spellcheck="false" data-json="${escape(path)}">${escape(text)}</textarea></label>
    <div class="inline-actions">${button("应用参数", "apply-json", path)}${button("撤销编辑", "reset-json", path, "subtle")}<span class="json-status" aria-live="polite"></span></div></details>`;
}

function panel(title, description, body, action = "", extra = "") {
  return `<section class="panel ${extra}"><div class="panel-heading"><div><h2>${title}</h2>${description ? `<p>${description}</p>` : ""}</div>${action}</div>${body}</section>`;
}

function workers() { return config.models.filter((model) => model.role !== "router"); }
function routers() { return config.models.filter((model) => model.role !== "worker"); }
function lookup(id) { return config.models.find((model) => model.id === id); }
function modelName(id, empty = "未指定") { return lookup(id)?.name || (id ? `失效引用 · ${id}` : empty); }
function modelOptions(models, empty, selected = "") {
  const choices = models.map((model) => [model.id, `${model.name || model.id}${model.enabled ? "" : "（停用）"}`]);
  if (selected && !models.some((model) => model.id === selected)) choices.unshift([selected, `${modelName(selected)}（需重新指定）`]);
  return [["", empty], ...choices];
}

function modelGlyph(model, router = false) {
  const kind = router ? "router" : (["VLA", "Policy"].includes(model.kind) ? "vla" : model.kind === "VLM" ? "vlm" : "llm");
  return `<span class="model-glyph ${kind}">${icon(router ? "route" : kind === "vla" ? "act" : "layers")}</span>`;
}

function renderModels() {
  const selected = lookup(modelId);
  const list = `<div class="model-list">${config.models.map((model) => `<button type="button" class="model-item${model.id === modelId ? " active" : ""}" data-action="choose-model" data-id="${escape(model.id)}" aria-pressed="${model.id === modelId}">
    ${modelGlyph(model, model.role === "router")}<span><strong>${escape(model.name || model.id)}</strong><small>${escape(roles[model.role])} · ${escape(model.kind)}</small></span>${model.enabled ? "" : '<span class="status-pill neutral">停用</span>'}</button>`).join("")}</div>`;
  const details = selected ? renderModelDetails(selected) : panel("模型详情", "", '<p class="empty">添加或选择一个模型，开始配置。</p>');
  return `<div class="models-grid">${panel("模型池", `${config.models.length} 个模型实例`, list, button("添加模型", "add-model", "", "primary"))}${details}</div>`;
}

function renderModelDetails(model) {
  const isBound=config.router.modelId===model.id||config.subtask.executors.some(item=>
    bindings[item.id]&&(item.agentModelId===model.id||item.policyModelId===model.id));
  if(isBound){
    return panel(escape(model.name || model.id),"",`<div class="panel-body form-stack">
      <dl class="settings-summary"><div><dt>实际模型</dt><dd>${escape(model.model)}</dd></div>
      <div><dt>服务商或协议</dt><dd>${escape(model.provider)}</dd></div>
      <div><dt>用途</dt><dd>${escape(roles[model.role])} · ${escape(model.kind)}</dd></div></dl>
      <div class="inline-actions">${config.router.modelId===model.id?button("配置阶段识别","open-view","policy"):button("查看执行方案","library-tab","executors")}</div>
    </div>`);
  }
  const path = `models.${config.models.indexOf(model)}`;
  const routingActions = model.role !== "worker"
    ? button("配置阶段识别", "open-view", "policy", "secondary")
    : "";
  return panel(escape(model.name || model.id), `实例 ID · <span class="mono">${escape(model.id)}</span>`, `<div class="panel-body form-stack">
    <div class="inline-actions model-detail-actions">${toggle("启用模型", `${path}.enabled`, model.enabled)}${routingActions}${button("复制", "duplicate-model", model.id)}${button("删除", "delete-model", model.id, "danger")}</div>
    <div class="form-grid">
      ${inputField("显示名称", `${path}.name`, model.name)}
      ${selectField("模型角色", `${path}.role`, entries(roles), model.role)}
      ${selectField("模型类型", `${path}.kind`, ["LLM", "VLM", "VLA", "Policy", "Heuristic"].map((kind) => [kind, kind]), model.kind)}
      ${inputField("服务商 / 协议标识", `${path}.provider`, model.provider, { placeholder: "如 compatible、lerobot 或自定义标识" })}
      ${inputField("实际模型标识", `${path}.model`, model.model)}
      ${inputField("服务地址", `${path}.endpoint`, model.endpoint, { placeholder: "https://…，可留空" })}
      ${inputField("能力标签", `${path}.capabilities`, model.capabilities.join(", "), { help: "以逗号分隔，如 text、image、state、action，可自定义。" })}
      ${numberField("优先级", `${path}.priority`, model.priority, 0, 1, { help: "评分持平时优先级数值较高者优先。" })}
    </div>
    <div class="section-divider"><h3>推理和资源</h3></div>
    <div class="form-grid">
      ${numberField("温度", `${path}.temperature`, model.temperature, 0, .01, { max: 2 })}
      ${numberField("最大输出 Token", `${path}.maxTokens`, model.maxTokens, 1)}
      ${numberField("调用超时（ms）", `${path}.timeoutMs`, model.timeoutMs, 1)}
      ${numberField("估算延迟（ms）", `${path}.estimatedLatencyMs`, model.estimatedLatencyMs, 0, "any")}
      ${numberField("估算单次成本（USD）", `${path}.estimatedCost`, model.estimatedCost, 0, "any")}
    </div>
    ${jsonEditor("自定义模型参数", `model:${model.id}`, model.params, "可填设备、动作块长度、采样参数、凭据引用或模型适配器参数。")}
  </div>`);
}

function emptyTrace(title, text) {
  return `<div class="empty-trace">${icon("route")}<h3>${title}</h3><p>${text}</p></div>`;
}

function setRoutingExpanded(expanded) {
  byId("routing-toggle").setAttribute("aria-expanded", String(expanded));
  byId("routing-links").hidden = !expanded;
}

function setPlatformNavExpanded(expanded) {
  const control = document.querySelector(".mobile-nav-toggle");
  control.setAttribute("aria-expanded", String(expanded));
  byId("navigation").dataset.mobileOpen = String(expanded);
}

function render(focusPath) {
  for (const control of byId("routing-links").querySelectorAll("button")) {
    const isCurrent = control.dataset.id === page;
    control.classList.toggle("active", isCurrent);
    if (isCurrent) control.setAttribute("aria-current", "page");
    else control.removeAttribute("aria-current");
  }
  byId("breadcrumb-view").textContent = views[page][0];
  const view = byId("view");
  if(view.dataset.page===page){
    for(const details of view.querySelectorAll("details[data-disclosure]"))
      disclosureState.set(details.dataset.disclosure,details.open);
  }
  view.dataset.page=page;
  byId("view").innerHTML = { overview: renderOverview, models: renderLibrary, policy: renderPolicy, replay: renderReplay }[page]();
  for(const details of view.querySelectorAll("details[data-disclosure]")){
    if(disclosureState.has(details.dataset.disclosure))details.open=disclosureState.get(details.dataset.disclosure);
    details.addEventListener("toggle",()=>disclosureState.set(details.dataset.disclosure,details.open));
  }
  if (focusPath) [...byId("view").querySelectorAll("[data-path]")].find((el) => el.dataset.path === focusPath)?.focus();
}

function openView(view) {
  if (!Object.hasOwn(views, view)) return;
  page = view;
  document.dispatchEvent(new CustomEvent("tieract:navigate",{detail:{path:"routing/"+view}}));
  render();

  byId("view").focus({ preventScroll: true });
}

function assign(root, path, value) {
  const pieces = path.split(".");
  const key = pieces.pop();
  const target = pieces.reduce((current, piece) => current[piece], root);
  target[key] = value;
}

function shift(list, index, direction) {
  const other = index + direction;
  if (other >= 0 && other < list.length) [list[index], list[other]] = [list[other], list[index]];
}

function clearReplay() {
  if (!outcome) return;
  outcome = null;
  const output = byId("replay-output");
  if (output) output.innerHTML = emptyTrace("参数已更新", "再次试跑可查看新参数对应的决策轨迹。");
}

function onField(event) {
  const element = event.target;
  const path = element.dataset.path;
  if (event.type === "input" && element.dataset.json !== undefined) {
    jsonDrafts.set(element.dataset.json, element.value);
    element.closest(".json-editor").querySelector(".json-status").textContent = "有待应用的修改";
  }
  if (!path) return;
  const discrete = element.tagName === "SELECT" || element.type === "checkbox";
  if (discrete !== (event.type === "change")) return;
  let value = element.value;
  if (element.type === "checkbox") value = element.checked;
  if (element.type === "number") value = element.value === "" ? null : element.valueAsNumber;
  if (path.endsWith(".capabilities")) value = [...new Set(value.split(/[,，]/).map((part) => part.trim()).filter(Boolean))];
  if (path.startsWith("sample.")) {
    assign(sample, path.slice(7), value);
    clearReplay();
    return;
  }
  if (path.startsWith("event-score:") || path.startsWith("event-result:")) {
    const [kind, index, id] = path.split(":");
    const item = sample.events[Number(index)];
    const values = kind === "event-score" ? item.scores : item.outcomes;
    if (value === null || value === "") delete values[id];
    else values[id] = value;
    clearReplay();
    return;
  }
  assign(config, path, value);
  if (path.startsWith("subtask.executors.") && path.endsWith(".type")) {
    const item = config.subtask.executors[Number(path.split(".")[2])];
    applyBinding(item,"");
  }
  if (path.startsWith("subtask.executors.") && path.endsWith(".enabled") && !value) {
    const item=config.subtask.executors[Number(path.split(".")[2])];
    if(recognizerExecutorId===item.id)selectRecognizer("");
  }
  if (path.startsWith("models.") && path.endsWith(".role")) {
    const id = config.models[Number(path.split(".")[1])].id;
    if (value === "worker" && config.router.modelId === id) selectRecognizer("");
    if (value === "router" && config.subtask.executors.some((item) => item.agentModelId === id || item.policyModelId === id)) {
      flash("请更新引用此模型的执行方案");
    }
  }
  changeConfig();
  if (discrete) {
    render(path);
  } else if (path === "name") {
    const badge = byId("configuration-validity");
    if (badge) {
      const count = validateConfiguration(config).length;
      badge.textContent = count ? `${count} 项待校验` : "配置有效";
      badge.className = `status-pill ${count ? "warn" : "good"}`;
    }
  }
}

function run() {
  const fields = byId("view").querySelectorAll('input[type="number"]');
  for (const field of fields) {
    if (!field.reportValidity()) return;
  }
  if (!checkConfig()) return;
  outcome = subEngine.simulate(config, sample);
  render();
  const output = byId("replay-output");
  output.setAttribute("tabindex", "-1");
  output.focus({ preventScroll: true });
  output.closest(".panel").scrollIntoView({ block: "start" });
}

function dropModel(id) {
  config.models = config.models.filter((model) => model.id !== id);
  if (config.router.modelId === id) selectRecognizer("");
  for (const item of config.subtask.executors) {
    if (item.agentModelId === id) item.agentModelId = "";
    if (item.policyModelId === id) item.policyModelId = "";
  }
  modelId = config.models[0]?.id;
  jsonDrafts.delete(`model:${id}`);
  byId("notice").close();
  changeConfig();
  render();
}

function dropExecutor(id) {
  applyBinding(getExecutor(id),"");
  config.subtask.executors = config.subtask.executors.filter((item) => item.id !== id);
  for (const stage of config.subtask.stages) {
    stage.primaryIds = stage.primaryIds.filter((itemId) => itemId !== id);
    stage.fallbackIds = stage.fallbackIds.filter((itemId) => itemId !== id);
  }
  for (const event of sample.events) {
    delete event.scores[id];
    delete event.outcomes[id];
  }
  executorId = config.subtask.executors[0]?.id;
  jsonDrafts.delete(`executor:${id}`);
  byId("notice").close();
  changeConfig();
  render();
}

function checkConfig() {
  const issues = validateConfiguration(config);
  if (jsonDrafts.size) issues.unshift({ path: "params", message: "请应用扩展参数的修改，或在对应编辑框撤销编辑。" });
  if (issues.length) {
    issuesDialog("请先修正配置", issues);
    return false;
  }
  return true;
}

function exportConfig() {
  if (!checkConfig()) return;
  const blob = new Blob([JSON.stringify(config, null, 2) + "\n"], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const filename = config.name.trim().replace(/[\\/:*?"<>|\x00-\x1f]/g, "-").slice(0, 80) || "routing-config";
  link.href = url;
  link.download = `${filename}.json`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  flash("已导出路由配置");
}

async function importConfig(event) {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  let data;
  try {
    data = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
  } catch {
    notice("无法读取配置", "<p>请选用有效的 JSON 配置文件。</p>");
    return;
  }
  const legacy = data?.schemaVersion === 1;
  const issues = legacy ? engine.validate(data) : validateConfiguration(data);
  if (issues.length) {
    issuesDialog("导入配置未通过校验", issues);
    return;
  }
  config = legacy ? migrate(data) : data;
  modelId = config.models[0]?.id;
  executorId = config.subtask.executors[0]?.id;
  libraryTab = "executors";
  jsonDrafts.clear();
  outcome = null;
  scenario = "normal";
  sample = createSample(scenario);
  bindings={};currentVersion=null;unsavedDraft=null;selectRecognizer("");budgetMode="verified_total";decisionLimit=null;strategy="subtask";samplingSeed=0;actionsPerSegment=1;revision++;renderVersionChoices();syncControls();
  writeDraft();
  openView("overview");
  flash(legacy ? "已迁移模型配置，子任务采用示例分工" : "已导入配置");
}

function updateJson(control, id, reset) {
  const editor = control.closest(".json-editor");
  const box = editor.querySelector("textarea");
  const status = editor.querySelector(".json-status");
  const scopes = { model: ["models", config.models], executor: ["subtask.executors", config.subtask.executors], stage: ["subtask.stages", config.subtask.stages] };
  const [scope, itemId] = id.split(":");
  const [scopePath, items] = scopes[scope] || [];
  const index = items?.findIndex((item) => item.id === itemId);
  const path = index >= 0 ? `${scopePath}.${index}.params` : id;
  if (reset) {
    const restored = path.split(".").reduce((current, key) => current[key], config);
    box.value = JSON.stringify(restored, null, 2);
    jsonDrafts.delete(id);
    status.textContent = "已撤销本次编辑";
    return;
  }
  let value;
  try {
    value = JSON.parse(box.value);
    if (!value || Array.isArray(value) || typeof value !== "object") throw new Error();
  } catch {
    status.textContent = "请输入有效的 JSON 对象。";
    box.focus();
    return;
  }
  const draft = clone(config);
  assign(draft, path, value);
  const issue = validateConfiguration(draft).find((issue) => issue.path === path || issue.path.startsWith(`${path}.`) || issue.path.startsWith(`${path}[`));
  if (issue) {
    status.textContent = issue.message;
    box.focus();
    return;
  }
  assign(config, path, value);
  jsonDrafts.delete(id);
  box.value = JSON.stringify(value, null, 2);
  status.textContent = "参数已应用";
  changeConfig();
}

function editChain(action, reference) {
  const [stageIndex, key, position] = reference.split(":");
  const stage = config.subtask.stages[Number(stageIndex)];
  const list = stage[key];
  const index = Number(position);
  switch (action) {
    case "add-chain": {
      const used = new Set([...stage.primaryIds, ...stage.fallbackIds]);
      const next = config.subtask.executors.find((item) => !used.has(item.id));
      if (next) list.push(next.id);
      break;
    }
    case "remove-chain": list.splice(index, 1); break;
    case "up-chain": shift(list, index, -1); break;
    case "down-chain": shift(list, index, 1); break;
  }
}

function editEvents(action, index) {
  switch (action) {
    case "add-event": {
      const active = config.subtask.stages.filter((stage) => stage.enabled);
      sample.events.push(newEvent(active[sample.events.length]));
      break;
    }
    case "remove-event": sample.events.splice(index, 1); break;
    case "up-event": shift(sample.events, index, -1); break;
    case "down-event": shift(sample.events, index, 1); break;
  }
  outcome = null;
  render();
}

root.addEventListener("click", (event) => {
  const control = event.target.closest("[data-action]");
  if (!control) return;
  const { action, id = "" } = control.dataset;
  const index = Number(id);
  switch (action) {
    case "toggle-routing": setRoutingExpanded(control.getAttribute("aria-expanded") === "false"); return;
    case "toggle-platform-nav": setPlatformNavExpanded(control.getAttribute("aria-expanded") === "false"); return;
    case "open-view": openView(id); return;
    case "library-tab": libraryTab = id; render(); return;
    case "edit-model": modelId = id; libraryTab = "models"; openView("models"); return;
    case "choose-model": modelId = id; render(); return;
    case "edit-executor": executorId = id; libraryTab = "executors"; openView("models"); return;
    case "choose-executor": executorId = id; render(); return;
    case "preset":
      scenario = id;
      sample = createSample(id);
      outcome = null;
      render();
      return;
    case "add-event":
    case "remove-event":
    case "up-event":
    case "down-event": editEvents(action, index); return;
    case "run": run(); return;
    case "import": byId("import-file").click(); return;
    case "export": exportConfig(); return;
    case "validate": if (checkConfig()) flash("配置校验通过"); return;
    case "apply-json": updateJson(control, id, false); return;
    case "reset-json": updateJson(control, id, true); return;
    case "add-model": {
      const model = engine.newModel();
      config.models.push(model);
      modelId = model.id;
      break;
    }
    case "duplicate-model": {
      const model = lookup(id);
      const copy = { ...clone(model), id: engine.newModel().id, name: `${model.name} 副本` };
      config.models.push(copy);
      modelId = copy.id;
      break;
    }
    case "delete-model":
      notice("删除模型实例", `<p>将删除 <strong>${escape(modelName(id))}</strong>，并清空该实例的识别和执行绑定。相关执行方案需要重新选配模型。</p>`,
        button("确认删除", "confirm-delete-model", id, "danger"));
      return;
    case "confirm-delete-model": dropModel(id); return;

    case "add-executor": {
      const item = subEngine.newExecutor("vla", config.models);
      config.subtask.executors.push(item);
      executorId = item.id;
      break;
    }
    case "duplicate-executor": {
      const item = getExecutor(id);
      const copy = { ...clone(item), id: subEngine.newExecutor(item.type, config.models).id, name: `${item.name} 副本` };
      config.subtask.executors.push(copy);
      if(bindings[id])bindings[copy.id]=bindings[id];
      executorId = copy.id;
      break;
    }
    case "delete-executor":
      notice("删除执行方案", `<p>将删除 <strong>${escape(executorName(id))}</strong>，并清理子任务分工和回放中的对应引用。</p>`,
        button("确认删除", "confirm-delete-executor", id, "danger"));
      return;
    case "confirm-delete-executor": dropExecutor(id); return;
    case "add-stage": {
      const stage=subEngine.newStage(config.subtask.executors);
      config.subtask.stages.push(stage);
      disclosureState.set('stage-'+stage.id,true);
      break;
    }
    case "remove-stage": {
      const [stage] = config.subtask.stages.splice(index, 1);
      for (const item of sample.events) {
        if (item.stageId === stage.id) item.stageId = "";
      }
      jsonDrafts.delete(`stage:${stage.id}`);
      break;
    }
    case "up-stage": shift(config.subtask.stages, index, -1); break;
    case "down-stage": shift(config.subtask.stages, index, 1); break;
    case "add-chain":
    case "remove-chain":
    case "up-chain":
    case "down-chain": editChain(action, id); break;
    default: return;
  }
  changeConfig();
  render();
});

root.addEventListener("input", onField);
root.addEventListener("change", onField);
byId("import-file").addEventListener("change", importConfig);
window.addEventListener("pagehide", () => {
  if (saveTimer !== undefined) writeDraft();
});
byId("routing-links").innerHTML = entries(views).map(([key, [label, glyph]]) =>
  `<li><button type="button" class="nav-item nav-child" data-action="open-view" data-id="${key}">${icon(glyph)}<span>${label}</span></button></li>`).join("");
attachWorkspaceControls();
loadWorkspace();
render();
writeDraft();
return next=>{if(Object.hasOwn(views,next)){page=next;render();}};

}

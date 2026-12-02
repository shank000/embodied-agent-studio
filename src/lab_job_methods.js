import {harnessNames, uniLiberoHarness} from './agent_harness.js';
import {isEvaluationJob} from './job_card.js';

const asList = value => Array.isArray(value) ? value : [];
const text = value => typeof value === 'string' ? value.trim() : '';
const ids = values => [...new Set(values.filter(value => typeof value === 'string' && value))];

function configuredIds(spec) {
  return asList(spec?.method_ids).length ? spec.method_ids : [spec?.method_id];
}

function capturedMethod(source, id) {
  const single = source?.method;
  return source?.methods?.[id] ||
    ((single?.id || single?.method_id || source?.spec?.method_id) === id ? single : null);
}

function methodFacts(recipe) {
  const agent = recipe?.agent;
  const policy = recipe?.policy;
  const hasAgent = agent && recipe.mode !== 'policy';
  const harness = hasAgent ? text(agent.harness) : '';
  let actors = '';
  const models = [];
  if (hasAgent) {
    if (agent.router?.enabled) {
      const targets = asList(agent.router.targets)
        .filter(target => text(target?.model) && Number.isFinite(target.weight) && target.weight > 0);
      models.push(targets.length
        ? targets.map(target => `${target.model}（权重 ${target.weight}）`).join('、')
        : '路由模型未记录');
    } else if (text(agent.model)) models.push(text(agent.model));
    if ((harness === 'uni_robot_agent' || harness === uniLiberoHarness) &&
        typeof agent.autonomy_actor_enabled === 'boolean') {
      const actor = text(agent.autonomy_actor_model);
      actors = agent.autonomy_actor_enabled ? ['Hybrid', actor].filter(Boolean).join(' · ') : 'Direct';
    }
  }
  if (policy && recipe.mode !== 'agent' && text(policy.model)) models.push(`策略模型 ${text(policy.model)}`);
  const generation = recipe?.evolution_generation;
  return {
    harness: Object.hasOwn(harnessNames, harness) ? harnessNames[harness] : harness,
    routing: Boolean(hasAgent && agent.router?.enabled),
    actors,
    model: models.join(' · '),
    version: Number.isSafeInteger(generation) && generation >= 0 ? `G${generation}` : '',
  };
}

export function savedEvaluationMethods(job) {
  if (!isEvaluationJob(job)) return [];
  const plan = job.frozen_plan;
  const attempted = new Map();
  for (const attempt of asList(job.attempts)) {
    if (typeof attempt?.method_id === 'string' && attempt.method_id &&
        (!attempted.has(attempt.method_id) || !attempted.get(attempt.method_id))) {
      attempted.set(attempt.method_id, text(attempt.method_name));
    }
  }
  const order = ids([...configuredIds(job.spec), ...configuredIds(plan?.spec)]);
  const stored = ids([
    ...Object.keys(plan?.methods || {}), ...Object.keys(job.methods || {}),
    plan?.method?.id || plan?.method?.method_id, job.method?.id || job.method?.method_id,
  ]);
  const actual = attempted.size
    ? ids([...order.filter(id => attempted.has(id)), ...attempted.keys()])
    : order.length ? order : stored;
  if (!actual.length && (plan?.method || job.method)) actual.push(null);
  return actual.map(id => {
    const frozen = id ? capturedMethod(plan, id) : plan?.method;
    const recorded = id ? capturedMethod(job, id) : job.method;
    const recipe = frozen?.recipe || recorded?.recipe;
    return {
      name: text(recipe?.name) || text(frozen?.name) || text(recorded?.name) ||
        attempted.get(id) || '方法名称未记录',
      ...methodFacts(recipe),
    };
  });
}

export function createLabJobMethods(doc) {
  const node = (tag, className, value) => {
    const element = doc.createElement(tag);
    if (className) element.className = className;
    if (value) element.textContent = value;
    return element;
  };
  const root = node('section', 'lab-job-methods');
  root.hidden = true;
  root.setAttribute('aria-label', '测评方法');
  let key = '';
  return {
    root,
    update(job) {
      const visible = isEvaluationJob(job);
      root.hidden = !visible;
      if (!visible) {
        if (key) root.replaceChildren();
        key = '';
        return;
      }
      const methods = savedEvaluationMethods(job), next = JSON.stringify([job.id, methods]);
      if (key === next) return;
      key = next;
      const label = node('h4', 'lab-job-methods-label', '测评方法');
      if (!methods.length) {
        root.replaceChildren(label, node('p', 'lab-job-method-model', '此记录未保存方法配置。'));
        return;
      }
      const list = node('ol', 'lab-job-method-list');
      for (const [index, method] of methods.entries()) {
        const item = node('li', 'lab-job-method');
        const main = node('div', 'lab-job-method-info');
        const heading = node('div', 'lab-job-method-heading');
        heading.append(node('strong', '', method.name));
        for (const chip of [method.version, method.harness, method.routing && '加权路由', method.actors].filter(Boolean)) {
          heading.append(node('span', 'lab-job-method-chip', chip));
        }
        main.append(heading);
        if (method.model) main.append(node('p', 'lab-job-method-model', method.model));
        if (methods.length > 1) item.append(node('span', 'lab-job-method-order', String(index + 1)));
        item.append(main);
        list.append(item);
      }
      root.replaceChildren(label, list);
    },
  };
}

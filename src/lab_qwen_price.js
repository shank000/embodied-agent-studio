// Beijing public online rates, verified 2026-11-19. The two billing currencies
// have independent prices per million tokens on the official Chinese/English pages.
export const qwenPriceSource = 'https://help.aliyun.com/zh/model-studio/model-pricing';
export const qwenTokenPlanUsageSource = 'https://platform.qianwenai.com/docs/token-plan/token-plan-usage-quota';
const tariffs = {
  usd: {input: 1.413, read: .071, write5m: 1.767, write1h: 2.827, output: 4.24},
  cny: {input: 10, read: .5, write5m: 12.5, write1h: 20, output: 30}
};
const exactModel = 'qwen4-max';
// Beijing standard rates serve as a clearly labeled same-model reference.
const publishedReferences = {
  [exactModel]: {tariffs, sourceUrl: qwenPriceSource},
  'qwen3.8-flash': {
    sourceUrl: 'https://help.aliyun.com/zh/model-studio/qwen3-8-flash',
    tariffs: {usd: {input: .113, read: .014, output: .382}, cny: {input: .8, read: .1, output: 2.7}},
  },
};
const counter = value => Number.isSafeInteger(value) && value >= 0;
const validRate = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
const rows = values => Array.isArray(values) ? values : [];

function frozenAgent(job, runId) {
  if (!runId) return null;
  const plan = job?.frozen_plan;
  if (!plan) return null;
  const methods = rows(plan.spec?.method_ids);
  const ids = new Set();
  for (const attempt of rows(job.attempts)) {
    for (const execution of [attempt, ...rows(attempt.previous_attempts)]) {
      if (execution?.run_id !== runId) continue;
      const id = execution.method_id || attempt.method_id || (methods.length === 1 ? methods[0] : undefined);
      if (!id) return null;
      ids.add(id);
    }
  }
  if (ids.size !== 1) return null;
  const [id] = ids;
  const method = plan.methods?.[id] || (id === plan.spec?.method_id ? plan.method : null);
  return ['agent', 'hybrid'].includes(method?.recipe?.mode) ? method.recipe.agent : null;
}

function isBeijingEndpoint(address) {
  try {
    const url = new URL(address);
    return url.origin === 'https://dashscope.aliyuncs.com' && !url.username && !url.password &&
      /^\/compatible-mode\/v1\/?$/.test(url.pathname) && !url.search && !url.hash;
  } catch { return false; }
}

function isTokenPlanEndpoint(address) {
  try {
    const url = new URL(address);
    return ['https://token-plan.maas.qianwenaiapi.com', 'https://token-plan.cn-beijing.maas.aliyuncs.com',
      'https://token-plan.maas.qwencloudapi.com', 'https://token-plan.ap-southeast-1.maas.aliyuncs.com'].includes(url.origin) &&
      !url.username && !url.password && !url.search && !url.hash &&
      /^\/(compatible-mode\/v1|apps\/anthropic(?:\/v1)?)\/?$/.test(url.pathname);
  } catch { return false; }
}

function withFrozenBilling(call, agent) {
  if (!call) return call;
  let source = agent;
  if (agent.router?.enabled === true) {
    const id = call.probability_router?.target_id;
    if (!id) return call;
    const targets = rows(agent.router.targets).filter(target => target?.id === id);
    if (targets.length !== 1) return call;
    [source] = targets;
  } else if (call.probability_router?.target_id) return call;
  const identity = source.model && (call.requested_model || call.model) === source.model &&
    (!call.routing?.resolved_model || call.routing.resolved_model === source.model) &&
    call.provider === source.provider;
  if (!identity) return call;
  const api = ['compatible', 'openai', 'anthropic'].includes(source.provider);
  const tokenPlan = api && isTokenPlanEndpoint(source.base_url);
  const price = source.price;
  const frozenPrice = validRate(price?.input) && validRate(price?.output) ? {
    input_per_million: price.input, output_per_million: price.output, cached_input_per_million: price.cached_input,
    currency: 'USD', basis: 'user_configured_snapshot', status: 'ready',
  } : null;
  if (tokenPlan || frozenPrice) {
    return {...call, ...(tokenPlan ? {frozenTokenPlan: true} : {}), ...(frozenPrice ? {frozenModelPrice: frozenPrice} : {})};
  }
  return call.pricing?.provider === 'qwen' && call.pricing.model === exactModel &&
    source.model === exactModel && isBeijingEndpoint(source.base_url) ?
    {...call, frozenPriceRegion: 'china-beijing'} : call;
}

// Attach only billing context for matched requests. Never copy method settings into the chart cache.
export function attachLabPriceContext(data, job, runId) {
  const agent = frozenAgent(job, runId);
  if (!agent) return data;
  const apply = calls => rows(calls).map(call => withFrozenBilling(call, agent));
  return {...data, preparation_calls: apply(data.preparation_calls), session_calls: apply(data.session_calls),
    rounds: rows(data.rounds).map(round => ({...round, calls: apply(round.calls)}))};
}

// Only the standard online Chat endpoint uses this verified tariff. In the
// Responses-to-Chat adapter cache breakpoints/TTL are not forwarded, so only
// implicit reads can apply there. Other request paths need explicit write evidence.
export function qwenPublicEstimate(call) {
  const quote = call?.pricing;
  if (call?.frozenTokenPlan || quote?.provider !== 'qwen' || quote.model !== exactModel || quote.billing_kind !== 'api' ||
      quote.basis === 'user_configured_snapshot' || call.model !== exactModel ||
      (call.routing?.resolved_model && call.routing.resolved_model !== exactModel) ||
      (quote.region || call.frozenPriceRegion) !== 'china-beijing' || call.usage_scope !== 'request' ||
      !['complete', 'completed'].includes(call.status) || call.upstream_protocol !== 'chat_completions' ||
      call.upstream_endpoint?.replace(/^\//, '') !== 'chat/completions' ||
      (call.service_tier && !['auto','default','standard'].includes(call.service_tier))) return null;
  const usage = call.usage || {};
  const input = usage.input_tokens ?? usage.prompt_tokens;
  const output = usage.output_tokens ?? usage.completion_tokens;
  if (!counter(input) || !counter(output) || input > 1_000_000 ||
      (usage.total_tokens != null && usage.total_tokens !== input + output)) return null;
  const detail = usage.input_tokens_details || usage.prompt_tokens_details || {};
  const read = detail.cached_tokens;
  const implicitOnly = call.protocol === 'responses';
  let write = detail.cache_write_tokens ?? detail.cache_creation_input_tokens;
  const split = detail.cache_write_tokens_details || detail.cache_creation;
  let short = split?.ttl_5m_tokens ?? split?.ephemeral_5m_input_tokens;
  let long = split?.ttl_1h_tokens ?? split?.ephemeral_1h_input_tokens;
  if (write == null && short == null && long == null && implicitOnly) write = 0;
  if (write == null && counter(short) && counter(long)) write = short + long;
  if (!counter(write) || write > input) return null;
  if (write === 0) { short ??= 0; long ??= 0; }
  else if (counter(short) && long == null) long = write - short;
  else if (counter(long) && short == null) short = write - long;
  if (!counter(short) || !counter(long) || short + long !== write) return null;
  if (read != null && (!counter(read) || read + write > input)) return null;
  // The legacy Chat conversion wrote a zero for absent cache counters. It
  // cannot establish a zero-hit bill. Bound both extremes from the published rates.
  const knownRead = read != null && (read > 0 || call.usage_source === 'upstream');
  const minRead = knownRead ? read : 0;
  const maxRead = knownRead ? read : input - write;
  const amount = (rate, hits) => ((input - write - hits) * rate.input + hits * rate.read +
    short * rate.write5m + long * rate.write1h + output * rate.output) / 1_000_000;
  return {bounded: minRead !== maxRead, usdLow: amount(tariffs.usd, maxRead),
    usdHigh: amount(tariffs.usd, minRead), cnyLow: amount(tariffs.cny, maxRead),
    cnyHigh: amount(tariffs.cny, minRead)};
}


function directionalUsage(call) {
  const usage = call.usage || {};
  const input = usage.input_tokens ?? usage.prompt_tokens ?? call.input_tokens;
  const output = usage.output_tokens ?? usage.completion_tokens ?? call.output_tokens;
  if (!counter(input) || !counter(output)) return null;
  const detail = usage.input_tokens_details || usage.prompt_tokens_details || {};
  const cached = detail.cached_tokens ?? usage.cache_read_input_tokens ?? usage.prompt_cache_hit_tokens;
  const cachedInput = counter(cached) && cached <= input ? cached : null;
  return {input, output, cached: cachedInput};
}

function flatReference(usage, rates) {
  const readRate = rates.cached ?? rates.input;
  const amount = cached => ((usage.input - cached) * rates.input + cached * readRate +
    usage.output * rates.output) / 1_000_000;
  const first = amount(usage.cached ?? 0);
  const last = amount(usage.cached ?? usage.input);
  return validRate(first) && validRate(last) ? [Math.min(first, last), Math.max(first, last)] : null;
}

// A reference rate converts measured traffic to money without treating
// subscriptions, local proxies or opaque gateways as provider invoices.
export function publicModelEstimate(call) {
  if (!call || call.status === 'running') return null;
  const usage = directionalUsage(call);
  if (!usage) return null;

  const quote = call.frozenModelPrice || call.pricing;
  const model = call.routing?.resolved_model || call.model || call.requested_model;
  const validQuote = ['ready', 'stale'].includes(quote?.status) &&
    (!quote.model || quote.model === model || quote.model === call.requested_model) &&
    (!call.routing?.resolved_model || !quote.model || quote.model === call.routing.resolved_model) &&
    validRate(quote.input_per_million) && validRate(quote.output_per_million) &&
    !quote.long_context_threshold && !quote.input_bands && !quote.price_tiers && !quote.context_tiers &&
    !Object.keys(quote.unsupported || {}).length &&
    ['USD', 'CNY'].includes(quote.currency);
  if (validQuote) {
    const range = flatReference(usage, {input: quote.input_per_million, output: quote.output_per_million,
      cached: validRate(quote.cached_input_per_million) ? quote.cached_input_per_million : undefined});
    if (!range) return null;
    const [low, high] = range;
    const native = quote.currency === 'CNY';
    return {usdLow: native ? null : low, usdHigh: native ? null : high,
      cnyLow: native ? low : null, cnyHigh: native ? high : null,
      sourceUrl: quote.source_url, kind: quote.reference_kind === 'public_model_reference' ? 'public_model_reference' : 'price_estimate',
      configured: quote.basis === 'user_configured_snapshot', bounded: low !== high};
  }
  const reference = Object.hasOwn(publishedReferences, model) ? publishedReferences[model] : null;
  if (!reference || (call.usage_scope !== 'harness_session' && usage.input > 1_000_000)) return null;
  const estimate = ({input, output, read}) => flatReference(usage, {input, output, cached: read});
  const usd = estimate(reference.tariffs.usd);
  const cny = estimate(reference.tariffs.cny);
  if (usd === null || cny === null) return null;
  return {usdLow: usd[0], usdHigh: usd[1], cnyLow: cny[0], cnyHigh: cny[1],
    sourceUrl: reference.sourceUrl, kind: 'public_model_reference', bounded: usd[0] !== usd[1]};
}

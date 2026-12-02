const tokenCount = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
const list = value => Array.isArray(value) ? value : [];
const runSummaries = new WeakMap();

function returnedTokens(record) {
  const usage = record?.usage || {};
  const total = tokenCount(record?.total_tokens) ?? tokenCount(usage.total_tokens);
  if (total !== null) return total;
  const input = tokenCount(record?.input_tokens) ?? tokenCount(usage.input_tokens) ?? tokenCount(usage.prompt_tokens);
  const output = tokenCount(record?.output_tokens) ?? tokenCount(usage.output_tokens) ?? tokenCount(usage.completion_tokens);
  return input !== null && output !== null ? tokenCount(input + output) : null;
}

function callRecords(run) {
  const byId = new Map(), anonymous = [];
  const append = (call, session = false) => {
    if (!call || typeof call !== 'object') return;
    const entry = {call, session: session || call.usage_scope === 'harness_session'};
    if (typeof call.call_id !== 'string' || !call.call_id) {
      anonymous.push(entry);
      return;
    }
    const prior = byId.get(call.call_id);
    if (!prior || call.status !== 'running' || prior.call.status === 'running') byId.set(call.call_id, entry);
  };
  for (const call of list(run.preparation_calls)) append(call);
  for (const round of list(run.rounds)) for (const call of list(round?.calls)) append(call);
  for (const call of list(run.session_calls)) append(call, true);
  return [...byId.values(), ...anonymous];
}

// The archived Qwen session placeholder records CLI shutdown, not a separate
// model request. Its missing usage should not reduce coverage of request receipts.
function archivedQwenTokens(run, records) {
  if (run.active !== false || typeof run.run_id !== 'string' || !run.run_id
      || records.some(({call}) => call.harness !== 'qwen_code')) return null;
  const sessions = records.filter(({session}) => session);
  if (sessions.length !== 1) return null;
  const closure = sessions[0].call;
  if (closure.usage_scope !== 'harness_session' || closure.status !== 'cancelled'
      || !/^harness:[a-f0-9]{32}$/.test(closure.call_id) || returnedTokens(closure) !== null) return null;

  const requests = records.filter(({session}) => !session).map(({call}) => call);
  if (!requests.length) return {value: null, partial: true, evidence: {kind: 'qwen_session_missing'}};
  if (requests.some(call => call.usage_scope !== 'request' || call.usage_source !== 'qwen_cli_request'
      || !/^qwen-code:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(call.call_id)
      || call.status === 'running')) return null;

  const evidence = {kind: 'qwen_requests', requests: requests.length, withUsage: 0,
    cancelled: 0, failed: 0, otherMissing: 0};
  let total = 0;
  for (const request of requests) {
    const value = returnedTokens(request);
    if (value !== null) {
      total += value;
      evidence.withUsage++;
    } else if (['cancelled', 'interrupted'].includes(request.status)) {
      evidence.cancelled++;
    } else if (['error', 'failed'].includes(request.status)) {
      evidence.failed++;
    } else {
      evidence.otherMissing++;
    }
  }
  const value = evidence.withUsage ? tokenCount(total) : null;
  // Direct CLI telemetry starts at the first streamed envelope. With no session
  // total, N/N only proves coverage of the archived requests, not every API call.
  return {value, partial: true, evidence};
}

// A CLI session summary can cover the same provider requests as the detailed
// rows. Keep one basis per harness and retain gaps instead of estimating them.
export function summarizeTaskTokens(run) {
  if (!run || typeof run !== 'object') return null;
  if (runSummaries.has(run)) return runSummaries.get(run);
  const records = callRecords(run);
  const qwenArchive = archivedQwenTokens(run, records);
  if (qwenArchive) {
    runSummaries.set(run, qwenArchive);
    return qwenArchive;
  }
  const identified = new Set(records.map(({call}) => call.harness).filter(Boolean));
  const loneHarness = identified.size === 1 ? [...identified][0] : '';
  const groups = new Map();
  for (const {call, session} of records) {
    const key = call.harness || loneHarness;
    if (!groups.has(key)) groups.set(key, {requests: null, session: null, unknown: false});
    const group = groups.get(key), scope = session ? 'session' : 'requests';
    const value = returnedTokens(call);
    if (value === null) group.unknown = true;
    else group[scope] = (group[scope] ?? 0) + value;
  }
  let value = null, partial = false;
  for (const {requests, session, unknown} of groups.values()) {
    if (requests !== null || session !== null) value = (value ?? 0) + Math.max(requests ?? 0, session ?? 0);
    partial ||= unknown || (requests !== null && session !== null && requests !== session);
  }
  const summary = {value: tokenCount(value), partial};
  runSummaries.set(run, summary);
  return summary;
}

export function taskTokens(attempt, runSummary) {
  if (attempt?.status === 'not_run') return {value: null, partial: false};
  if (tokenCount(runSummary?.value) !== null) return {value: runSummary.value, partial: runSummary.partial === true};
  const value = returnedTokens(attempt);
  // Older per-attempt usage sometimes records only the last model response.
  return {value, partial: (value !== null && attempt?.usage_complete !== true) || runSummary?.partial === true};
}

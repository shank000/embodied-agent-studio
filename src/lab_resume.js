export function resumeSummary(job) {
  const attempts=Array.isArray(job?.attempts)?job.attempts:[];
  const eligible=job?.kind==='evaluation'&&['cancelled','interrupted','failed'].includes(job.status);
  const pending=attempts.filter(item=>item.status==='not_run').length;
  const interrupted=attempts.filter(item=>['cancelled','interrupted'].includes(item.status)).length;
  return {available:eligible&&pending+interrupted>0,pending,interrupted,
    remaining:pending+interrupted,preserved:attempts.length-pending-interrupted};
}

// Include prior interrupted executions in usage/cost, but never in success counts.
export function evaluationExecutions(job) {
  const attempts=Array.isArray(job?.attempts)?job.attempts:[];
  return attempts.flatMap(item=>[...(Array.isArray(item.previous_attempts)?item.previous_attempts:[]),item]);
}

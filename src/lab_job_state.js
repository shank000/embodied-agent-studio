const jobs=new WeakMap();
// HTTP Date and attempt.started_at share the server's clock. Keep this receipt
// outside persisted records and their change-detection fingerprints.
export const labResponseTimes=new WeakMap();

export function labJobFor(doc){
  return jobs.get(doc)?.record??null;
}

export function publishLabJob(doc, record){
  const prior=jobs.get(doc);
  if(!prior&&!record)return;
  const fingerprint=JSON.stringify(record);
  if(prior?.fingerprint===fingerprint)return;
  if(record)jobs.set(doc,{record,fingerprint});
  else jobs.delete(doc);
  doc.dispatchEvent(new doc.defaultView.CustomEvent('tieract:lab-job-state'));
}

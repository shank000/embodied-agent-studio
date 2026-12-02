const validRound=round=>Number.isSafeInteger(round)&&round>0;

function hasReadIssues(page){
  return !Array.isArray(page?.issues)||page.issues.length>0;
}

// An accepted plan event is written after the shared tool updates the plan.
// The lightweight interaction index is only used to select rounds to inspect.
const interactionEndpoint=runId=>'/api/lab/runs/'+encodeURIComponent(runId)+'/interactions';

export function readInteractionIndex(runId,request,signal){
  return request(interactionEndpoint(runId)+'?index=true&round=1',signal);
}

export async function readEffectivePlan(runId,request,signal,archivedIndex){
  const endpoint=interactionEndpoint(runId);
  const index=archivedIndex??await readInteractionIndex(runId,request,signal);
  if(index?.run_id!==runId||!Array.isArray(index.index))throw new Error('规划轮次索引无法核验。');
  let complete=index.active===false&&!hasReadIssues(index);
  // A round can have a tool failure without any missing archive data.
  const candidates=new Set();
  for(const row of index.index){
    if(!validRound(row?.round)||!Array.isArray(row?.tools)){
      complete=false;
    }
    if(validRound(row?.round)&&Array.isArray(row.tools)&&row.tools.some(name=>typeof name==='string'&&name.split('__').at(-1)==='update_plan'))candidates.add(row.round);
  }
  const events=[];
  for(const round of [...candidates].sort((a,b)=>a-b)){
    signal?.throwIfAborted();
    try{
      const page=await request(endpoint+'?round='+round,signal);
      const saved=page?.round;
      if(page?.run_id!==runId||saved?.round!==round||!Array.isArray(saved.events)){
        complete=false;
        continue;
      }
      complete&&=page.active===false&&!hasReadIssues(page);
      for(const event of saved.events){
        if(event?.event!=='plan')continue;
        if(event.data?.round===round)events.push(event);
        else complete=false;
      }
    }catch(error){
      if(signal?.aborted)throw error;
      complete=false;
    }
  }
  return {events,complete};
}

export function attemptRepeatLabel(item){
 const index=item?.repeat_index,count=item?.repeat_count;
 return Number.isInteger(index)&&Number.isInteger(count)&&count>1&&index>=1&&index<=count? `第 ${index} / ${count} 次`:'';
}

export function attemptSeedLabel(item){
 const seed=`种子 ${item?.seed??'未记录'}`,repeat=attemptRepeatLabel(item);
 return repeat?`${seed} · ${repeat}`:seed;
}

export function recordDisplayName(record){
  if(record.custom_name)return record.custom_name;
  const current=record.display_name||record.name||record.title;
  // Only a known generated suffix is presentation text. Model IDs and names
  // supplied by the user may themselves contain middle dots and are preserved.
  if(record.default_name&&(!current||current===record.default_name)){
    return record.default_name.replace(/ · (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}|\d{8}T\d{6})$/,' / $1');
  }
  return current||record.run_id||record.id||'实验记录';
}

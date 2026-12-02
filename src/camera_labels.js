// Presentation only. Never replace identifiers or infer a role from array order.
export function cameraDisplayLabel(id, fallback=id) {
  const value=String(id);
  const names={front:'前方',side:'侧方',wrist:'腕部',head:'头部',left_wrist:'左腕',right_wrist:'右腕'};
  if(names[value])return names[value];
  // Native R1Pro sensor links (colon paths and sanitized public IDs).
  const sensor=value.replaceAll(':','_');
  if(/(?:^|_)left_realsense_link_Camera(?:_|$)/i.test(sensor))return '左腕';
  if(/(?:^|_)right_realsense_link_Camera(?:_|$)/i.test(sensor))return '右腕';
  if(/(?:^|_)zed_link_Camera(?:_|$)/i.test(sensor))return '头部';
  return fallback;
}

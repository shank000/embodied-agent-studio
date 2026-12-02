// Owned display names only: never rewrite IDs, diagnostics, user data or logs.
export function engineLabel(id,name=id){
  return ({alfworld:'ALFWorld 文字',alfworld_thor:'ALFWorld 视觉',mujoco4:'MuJoCo 4',robocasa365:'RoboCasa365 · MuJoCo 真实厨房'})[id]||name;
}

import {marked} from 'marked';
import firstTask from '../docs/manual/FIRST_TASK.md?raw';
import apis from '../docs/manual/MODEL_APIS.md?raw';
import qwen from '../docs/manual/QWEN_CLOSED_LOOP.md?raw';
import choices from '../docs/manual/HARNESS_CHOICES.md?raw';
import troubleshooting from '../docs/manual/RESULTS_HELP.md?raw';
import training from '../docs/manual/TRAINING_EVALUATION.md?raw';
import community from '../docs/manual/SKILLS_PROFILE.md?raw';
import usage from '../docs/USAGE.md?raw';
import router from '../docs/PROBABILITY_ROUTER.md?raw';
import harnesses from '../docs/NATIVE_ROBOT_HARNESSES.md?raw';
import autonomy from '../docs/AUTONOMOUS_HARNESS.md?raw';

// Loaded only when the manual is requested, never by the active workspace.
export const documents = {
  'start':firstTask,
  'apis':apis,
  'qwen':qwen,
  'harness':choices,
  'router':router,
  'troubleshooting':troubleshooting,
  'training':training,
  'community':community,
  'native':harnesses,
  'autonomy':autonomy,
  'usage':usage,
};
export const parseManual = source => marked.parse(source);

import './lab_timeline.css';
import './lab_costs.css';
import './lab_progress.css';
import './attempt_inspector.css';
import './lab_acceptance.css';
import './lab_statistics.css';
import './model_usage.css';
import {initLab} from './lab.js';
import {installLabTimeline} from './lab_timeline.js';
import {installLabMonitor} from './lab_monitor.js';

export function mountLab(options) {
  const api = initLab(options);
  installLabTimeline();
  installLabMonitor();
  document.dispatchEvent(new CustomEvent('tieract:lab-mounted'));
  return api;
}

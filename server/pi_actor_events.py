"""Record actor evidence without changing the official scheduler or its decisions."""
import logging


class ActorEvents:
    def __init__(self, actor, emit):
        self.actor = actor
        self.info = actor.info
        self.emit = emit

    def record(self, phase, job, **fields):
        if not job:
            return
        try:
            self.emit({'type': 'pi_actor_evidence', 'phase': phase, 'job_id': job,
                       'model': self.info.model, **fields})
        except Exception:
            logging.getLogger(__name__).warning('Actor telemetry could not be recorded', exc_info=True)

    def predict(self, observation):
        from uni_robot_agent.execution import current_execution_id
        prediction = self.actor.predict(observation)
        self.record('predicted', current_execution_id())
        return prediction

    def on_tool_event(self, event):
        if event.tool_name != 'actor_act':
            return
        if event.phase == 'started':
            self.record('started', event.job_id or event.execution_id)
            return
        if event.phase == 'finished':
            output = event.output
            extra = output.extra if output is not None else {}
            execution = extra.get('execution') or {}
            fields = {key: execution[key] for key in ('acknowledged_commands', 'executed_actions',
                      'chunks_executed', 'execution_started', 'execution_uncertain', 'no_execution', 'stop_reason')
                      if key in execution}
            self.record('finished', event.job_id or event.execution_id, call_ok=bool(output and output.success),
                        execution=fields or None, error_stage=extra.get('error_stage'),
                        no_execution=extra.get('no_execution') is True or bool(extra.get('validation')))


"""Read-only index and one interaction for the evaluation inspector."""
from .execution_trace import tool_interactions
from .rounds import timeline


def _names(values):
    return list(dict.fromkeys(value for value in values if isinstance(value, str) and value))


def _row_index(row):
    calls = row.get('calls', [])
    events = row.get('events', [])
    requested = [event for event in events if event['event'] == 'tool_call']
    receipts = [event for event in events if event['event'] in ('tool_result', 'tool_error')]
    legacy_output = any(event['event'] == 'model_output' for event in events)
    return {'round': row['round'], 'status': row['status'], 'elapsed_s': row.get('elapsed_s'),
            'model_count': len(calls), 'tool_count': len(requested),
            'models': _names(call.get('model') for call in calls),
            'tools': _names(event['data'].get('name') for event in [*requested, *receipts]),
            'has_model_output': legacy_output or any(
                call.get('public_text') or (call.get('reasoning') or {}).get('text') for call in calls),
            'issue': bool(row.get('error') or row.get('feedback_error')) or
            row['status'] in ('error', 'failed', 'blocked', 'limit', 'cancelled', 'interrupted', 'unverified') or
            any(call.get('error') or call.get('status') in ('error', 'failed') for call in calls) or
            any(event['event'] in ('tool_error', 'execution_error') for event in events)}


def inspect_interactions(run_id, *, round_number=None, include_index=False, view='round'):
    record = timeline(run_id, include_trace=view == 'trace')
    result = {key: record[key] for key in ('run_id', 'active', 'task_instruction', 'issues')}
    if view == 'trace':
        return {**result, 'execution_trace': record['execution_trace'],
                'probability_router': record['probability_router']}
    if view == 'session':
        return {**result, 'preparation_calls': record['preparation_calls'], 'session_calls': record['session_calls']}
    rows = {row['round']: row for row in record['rounds']}
    numbers = record['round_numbers']
    index = [_row_index(rows[number]) for number in numbers] if include_index or round_number is None else []
    if round_number is None and numbers:
        most_recent_output = next((row['round'] for row in index if row['has_model_output']), None)
        round_number = numbers[0] if record['active'] else most_recent_output or numbers[0]
    row = rows.get(round_number)
    result['round'] = {**row, 'tools': tool_interactions(row['events'], round_number)} if row else None
    if include_index:
        result.update(index=index, preparation_count=len(record['preparation_calls']),
                      session_count=len(record['session_calls']))
    return result

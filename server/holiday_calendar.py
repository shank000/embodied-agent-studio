"""Versioned national holiday dates for public token-price estimates.

Source (2026): State Council General Office, 国办发明电〔2025〕7号, 2025-11-04.
Official government republication checked 2026-10-22.
The announced nationwide holiday/rest periods interpret DeepSeek's otherwise
undefined "Chinese public holidays"; regional/individual leave is not included.
This calendar never turns a make-up working Saturday/Sunday into a weekday.

Additional years (2027+) can be installed without code changes via a verified
JSON cache at `artifacts/pricing/holiday_calendars.json` (or the path in
`TIERACT_HOLIDAY_CALENDARS`) or via `register_calendar()`.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
from threading import RLock

from .data_paths import data_path

CHINA_TIME = timezone(timedelta(hours=8))
SOURCE_URL = 'https://www.beijing.gov.cn/zhengce/zhengcefagui/202511/t20251104_4258873.html'
PRIMARY_URL = 'https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm'
CALENDAR_ID = 'cn-national-2026-gbfmd-2025-7-v1'
CALENDAR_CACHE_PATH = data_path('artifacts', 'pricing', 'holiday_calendars.json')
_DEFAULT_INTERPRETATION = '按国务院年度全国放假调休安排解释 Chinese public holidays；不因周末补班改变周一至周五限制。'
_HOLIDAY_PERIODS = (
    ('2026-01-01', '2026-01-03'), ('2026-02-15', '2026-02-23'),
    ('2026-04-04', '2026-04-06'), ('2026-05-01', '2026-05-05'),
    ('2026-06-19', '2026-06-21'), ('2026-09-25', '2026-09-27'),
    ('2026-10-01', '2026-10-07'),
)


def _compile_periods(periods, year):
    compiled = []
    if not isinstance(periods, (list, tuple)) or not periods:
        raise ValueError('节假日区间列表不能为空。')
    for item in periods:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError('节假日区间须为 [起始日期, 结束日期]。')
        first, last = date.fromisoformat(str(item[0])), date.fromisoformat(str(item[1]))
        if first > last or (first.year != year and last.year != year):
            raise ValueError(f'节假日区间 {item} 与年份 {year} 不匹配。')
        compiled.append((first, last))
    return tuple(compiled)


def validate_calendar_entry(entry):
    if not isinstance(entry, dict):
        raise ValueError('节假日日历项必须为 JSON 对象。')
    region = str(entry.get('region') or '').strip().upper()
    year = entry.get('year')
    if not region or len(region) > 16 or type(year) is not int or not 2020 <= year <= 2100:
        raise ValueError('节假日日历须包含有效的 region 与 year。')
    calendar_id = str(entry.get('calendar_id') or '').strip()
    source_url = str(entry.get('source_url') or '').strip()
    if not calendar_id or not source_url.startswith('https://'):
        raise ValueError('节假日日历须提供 calendar_id 与 HTTPS 官方来源链接。')
    compiled = _compile_periods(entry.get('periods'), year)
    return {
        'region': region,
        'year': year,
        'calendar_id': calendar_id,
        'source_url': source_url,
        'primary_url': str(entry.get('primary_url') or source_url).strip(),
        'document_date': str(entry.get('document_date') or ''),
        'checked_at': str(entry.get('checked_at') or ''),
        'coverage': str(entry.get('coverage') or year),
        'interpretation': str(entry.get('interpretation') or _DEFAULT_INTERPRETATION),
        'periods': tuple((first.isoformat(), last.isoformat()) for first, last in compiled),
        '_compiled': compiled,
    }


_BUNDLED_CALENDARS = {
    ('CN', 2026): validate_calendar_entry({
        'region': 'CN',
        'year': 2026,
        'calendar_id': CALENDAR_ID,
        'source_url': SOURCE_URL,
        'primary_url': PRIMARY_URL,
        'document_date': '2025-11-04',
        'checked_at': '2026-10-22',
        'coverage': '2026',
        'interpretation': _DEFAULT_INTERPRETATION,
        'periods': _HOLIDAY_PERIODS,
    }),
}

_LOCK = RLock()
_REGISTERED_CALENDARS: dict[tuple[str, int], dict] = {}
_CACHE_STAT: tuple[str, int, int, int] | None = None
_CACHED_FILE_CALENDARS: dict[tuple[str, int], dict] = {}


def calendar_cache_path():
    configured = os.environ.get('TIERACT_HOLIDAY_CALENDARS')
    return Path(configured) if configured else CALENDAR_CACHE_PATH


def _load_file_calendars():
    global _CACHE_STAT, _CACHED_FILE_CALENDARS
    path = calendar_cache_path()
    try:
        info = path.stat()
        key = (str(path), info.st_ino, info.st_mtime_ns, info.st_size)
    except OSError:
        with _LOCK:
            _CACHE_STAT = None
            _CACHED_FILE_CALENDARS = {}
        return {}
    with _LOCK:
        if _CACHE_STAT == key:
            return _CACHED_FILE_CALENDARS
    loaded = {}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        entries = raw.get('calendars', []) if isinstance(raw, dict) else raw if isinstance(raw, list) else []
        for item in entries:
            try:
                entry = validate_calendar_entry(item)
            except ValueError:
                continue
            loaded[(entry['region'], entry['year'])] = entry
    except (OSError, ValueError, TypeError):
        loaded = {}
    with _LOCK:
        _CACHE_STAT = key
        _CACHED_FILE_CALENDARS = loaded
    return loaded


def _all_calendars():
    file_calendars = _load_file_calendars()
    with _LOCK:
        merged = dict(_BUNDLED_CALENDARS)
        merged.update(file_calendars)
        merged.update(_REGISTERED_CALENDARS)
        return merged


def register_calendar(entry):
    """Register a verified regional/annual calendar entry in process memory."""
    validated = validate_calendar_entry(entry)
    with _LOCK:
        _REGISTERED_CALENDARS[(validated['region'], validated['year'])] = validated
    return {k: v for k, v in validated.items() if k != '_compiled'}


def unregister_calendar(region, year):
    with _LOCK:
        _REGISTERED_CALENDARS.pop((str(region).upper(), int(year)), None)


def save_calendar_entry(entry, path=None):
    """Atomically persist a verified annual calendar entry to the JSON cache."""
    validated = validate_calendar_entry(entry)
    target = Path(path) if path is not None else calendar_cache_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        existing = {}
        if target.is_file():
            try:
                data = json.loads(target.read_text(encoding='utf-8'))
                for item in (data.get('calendars') or [] if isinstance(data, dict) else []):
                    parsed = validate_calendar_entry(item)
                    existing[(parsed['region'], parsed['year'])] = {
                        k: (list(v) if k == 'periods' else v)
                        for k, v in parsed.items() if k != '_compiled'
                    }
            except (OSError, ValueError, TypeError):
                existing = {}
        serializable = {
            k: ([list(p) for p in v] if k == 'periods' else v)
            for k, v in validated.items() if k != '_compiled'
        }
        existing[(validated['region'], validated['year'])] = serializable
        payload = {
            'schema_version': 'tieract-holiday-calendars-v1',
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'calendars': [existing[k] for k in sorted(existing)],
        }
        raw = json.dumps(payload, ensure_ascii=False, indent=2) + '\n'
        fd, temp = tempfile.mkstemp(dir=target.parent, prefix='.holiday-', suffix='.json')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as out:
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        global _CACHE_STAT
        _CACHE_STAT = None
    return serializable


def calendar_coverage(region='CN'):
    region = str(region or '').strip().upper()
    calendars = _all_calendars()
    return sorted(year for (reg, year) in calendars if reg == region)


def calendar_status(region='CN', *, reference_date=None):
    """Report current holiday calendar coverage and proactive expiry warnings."""
    region = str(region or '').strip().upper()
    today = reference_date or datetime.now(CHINA_TIME).date()
    years = calendar_coverage(region)
    current_covered = today.year in years
    next_covered = (today.year + 1) in years
    year_end = date(today.year, 12, 31)
    days_remaining = (year_end - today).days
    warning = None
    if not current_covered:
        warning = (f'缺少 {region} {today.year} 年经核对的官方节假日日历，DeepSeek 峰谷费用将保留区间估算；'
                   f'可将国务院年度放假安排写入 {calendar_cache_path()}。')
    elif days_remaining <= 45 and not next_covered:
        warning = (f'{region} {today.year} 年节假日日历将在 {days_remaining + 1} 天后到期，尚未安装 '
                   f'{today.year + 1} 年官方放假安排（可写入 {calendar_cache_path()} 避免退化为区间估算）。')
    return {
        'region': region,
        'covered_years': years,
        'current_year': today.year,
        'current_year_covered': current_covered,
        'next_year_covered': next_covered,
        'days_until_year_end': days_remaining,
        'cache_path': str(calendar_cache_path()),
        'warning': warning,
    }


def resolve_public_holiday(instant, region):
    """Return a sourced calendar decision, or unknown outside explicit coverage."""
    if not isinstance(instant, datetime) or instant.tzinfo is None:
        return {'known': False, 'message': '调用时间缺失或无时区，不能匹配节假日日历。'}
    local_day = instant.astimezone(CHINA_TIME).date()
    region_code = str(region or '').strip().upper()
    result = {'known': False, 'region': region, 'year': local_day.year, 'date': local_day.isoformat(),
              'timezone': 'UTC+08:00'}
    calendars = _all_calendars()
    entry = calendars.get((region_code, local_day.year))
    if entry is None:
        covered = sorted(year for (reg, year) in calendars if reg == region_code)
        result['available_years'] = covered
        result['message'] = (
            f'尚未收录 {region} {local_day.year} 年经核对的官方节假日日历，保留峰谷范围。'
            f'可在 {calendar_cache_path()} 导入经核对的年度放假安排。'
        )
        return result
    holiday = any(first <= local_day <= last for first, last in entry['_compiled'])
    return {
        **result,
        'known': True,
        'is_holiday': holiday,
        'calendar_id': entry['calendar_id'],
        'source_url': entry['source_url'],
        'primary_url': entry['primary_url'],
        'document_date': entry['document_date'],
        'checked_at': entry['checked_at'],
        'coverage': entry['coverage'],
        'interpretation': entry['interpretation'],
    }

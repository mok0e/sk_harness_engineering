'''기본 제공: MES와 FDC 원본 조회.'''

import csv
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path


material_folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
data_folder = os.path.join(material_folder, 'data')
KST = timezone(timedelta(hours=9))


def get_mes_history(lot_id: str) -> list[dict]:
    '''lot의 공정 처리 이력을 순서대로 조회한다.'''
    db_uri = Path(os.path.join(data_folder, 'mes.sqlite')).as_uri() + '?mode=ro'
    with sqlite3.connect(db_uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute('''
            SELECT r.*, p.product_type
            FROM process_runs r
            JOIN lots l ON l.lot_id = r.lot_id
            JOIN products p ON p.product_id = l.product_id
            WHERE r.lot_id = ? ORDER BY r.step_order
        ''', (lot_id,)).fetchall()
    if not rows:
        raise ValueError(f'lot가 없습니다: {lot_id}')
    return [dict(row) for row in rows]


def parse_time(value: str) -> datetime:
    '''시간대가 포함된 시각을 한국 시간으로 변환한다.'''
    time = datetime.fromisoformat(value)
    if time.tzinfo is None:
        raise ValueError('시각에 +09:00과 같은 시간대를 포함해주세요.')
    return time.astimezone(KST)


def get_fdc_records(equipment_id: str, start_time: str, end_time: str) -> dict:
    '''시간 구간의 측정 요약, 이벤트와 기록 누락을 반환한다.'''
    start, end = parse_time(start_time), parse_time(end_time)
    if start >= end:
        raise ValueError('종료 시각은 시작 시각보다 늦어야 합니다.')
    with open(os.path.join(data_folder, 'fdc_measurements.csv'), encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    if equipment_id not in {row['equipment_id'] for row in rows}:
        raise ValueError(f'설비가 없습니다: {equipment_id}')

    # 제공된 수집 시간 안에서 예상되는 10분 간격의 측정 시점을 계산한다.
    expected = set()
    covered_seconds = 0
    for day in [2, 3]:
        coverage_start = datetime(2026, 11, day, 8, tzinfo=KST)
        coverage_end = coverage_start + timedelta(hours=9)
        covered_seconds += max(0, (min(end, coverage_end) - max(start, coverage_start)).total_seconds())
        for slot in range(54):
            time = coverage_start + timedelta(minutes=10 * slot)
            if start <= time < end:
                expected.add(time)

    summary = []
    for metric, unit in [('temperature', 'degC'), ('pressure', 'kPa')]:
        selected = [row for row in rows if row['equipment_id'] == equipment_id
                    and row['metric'] == metric and start <= parse_time(row['timestamp']) < end]
        values = [float(row['value']) for row in selected]
        actual = {parse_time(row['timestamp']) for row in selected}
        summary.append({
            'metric': metric, 'unit': unit, 'count': len(values),
            'min': min(values) if values else None, 'max': max(values) if values else None,
            'expected_count': len(expected), 'missing_count': len(expected - actual),
            'missing_times': [time.isoformat() for time in sorted(expected - actual)]
        })
    with open(os.path.join(data_folder, 'fdc_events.csv'), encoding='utf-8-sig') as f:
        events = [row for row in csv.DictReader(f) if row['equipment_id'] == equipment_id
                  and parse_time(row['start_time']) < end and parse_time(row['end_time']) > start]
    return {
        'equipment_id': equipment_id, 'start_time': start.isoformat(), 'end_time': end.isoformat(),
        'measurements': summary, 'events': events,
        'outside_collection_minutes': round(((end - start).total_seconds() - covered_seconds) / 60, 1)
    }


def read_reference(filename: str) -> str:
    '''설비 설명 또는 데이터 조회 기준을 읽는다.'''
    if filename not in ['equipment.md', 'data_guide.md']:
        raise ValueError('equipment.md 또는 data_guide.md를 지정해주세요.')
    with open(os.path.join(material_folder, 'resources', filename), encoding='utf-8') as f:
        return f.read()

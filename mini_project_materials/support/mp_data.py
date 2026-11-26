'''기본 제공: SQLite와 CSV의 자료 조회. 에이전트의 판단이나 조정 흐름은 포함하지 않는다.'''
import csv
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

material_folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def select(sql: str, parameters: tuple = ()) -> list[dict]:
    '''합성 원본 DB를 읽기 전용으로 조회한다. SQL은 이 모듈 내부에서만 지정한다.'''
    path = Path(material_folder, 'data', 'process_anomaly.sqlite').as_uri()
    with closing(sqlite3.connect(path + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, parameters)]


def read_csv(name: str) -> list[dict]:
    '''이 모듈이 지정한 CSV를 읽는다.'''
    with open(os.path.join(material_folder, name), encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def list_products() -> list[dict]:
    '''전체 합성 제품의 정의를 반환한다. 생산 실적은 포함하지 않는다.'''
    return select('SELECT * FROM products ORDER BY product_id')


def product_for_lot(lot_id: str) -> str:
    '''lot의 제품 ID를 반환한다.'''
    rows = select('SELECT product_id FROM lots WHERE lot_id = ?', (lot_id,))
    if not rows:
        raise ValueError('존재하지 않는 lot입니다.')
    return rows[0]['product_id']


def get_yield_records(product_id: str) -> dict:
    '''한 제품의 lot, wafer 수량과 불합격 분류를 반환한다.'''
    return {
        'product': select('SELECT * FROM products WHERE product_id = ?', (product_id,)),
        'lots': select('SELECT * FROM lot_yield WHERE product_id = ?', (product_id,)),
        'wafers': select('SELECT w.* FROM wafer_results w JOIN lots l USING(lot_id) WHERE l.product_id = ?', (product_id,)),
        'defects': select('SELECT d.*, w.lot_id, f.defect_name FROM wafer_defects d JOIN wafer_results w USING(wafer_id) JOIN lots l USING(lot_id) JOIN defect_definitions f ON d.family=f.family AND d.defect_code=f.defect_code WHERE l.product_id = ?', (product_id,))
    }


def get_process_records(lot_id: str, window_minutes: int = 0, followup: bool = False) -> dict:
    '''lot의 공정별 시간으로 FDC와 앞선 정비 기록을 연결한다.'''
    if not 0 <= window_minutes <= 60:
        raise ValueError('전후 조회 범위는 0~60분입니다.')
    runs = select('SELECT * FROM process_runs WHERE lot_id = ? ORDER BY step_order', (lot_id,))
    if not runs:
        raise ValueError('존재하지 않는 lot입니다.')
    readings = {r['measurement_id']: r for r in read_csv('data/fdc_measurements.csv')}
    checks = {r['check_id']: r for r in read_csv('data/maintenance_checks.csv')}
    if followup:
        readings.update({r['measurement_id']: r for r in read_csv('followup/MP-FU01/fdc_measurements_recovered.csv')})
        checks.update({r['check_id']: r for r in read_csv('followup/MP-FU01/maintenance_checks_update.csv')})
    events = read_csv('data/fdc_events.csv')
    maintenance = read_csv('data/maintenance_records.csv')
    results = []
    for run in runs:
        start = datetime.fromisoformat(run['start_time']) - timedelta(minutes=window_minutes)
        end = datetime.fromisoformat(run['end_time']) + timedelta(minutes=window_minutes)
        equipment = run['equipment_id']
        selected = [r for r in readings.values() if r['equipment_id'] == equipment and start <= datetime.fromisoformat(r['timestamp']) < end]
        # 수집 시간 안의 예상 시점만 계산한다. 누락을 0이나 정상으로 채우지 않는다.
        expected = []
        for day in (8, 9, 10):
            first = datetime.fromisoformat(f'2026-11-{day:02}T08:00:00+09:00')
            expected.extend((first + timedelta(minutes=10*i)).isoformat() for i in range(54)
                            if start <= first + timedelta(minutes=10*i) < end)
        actual = {(r['timestamp'], r['metric']) for r in selected}
        missing = [{'timestamp': t, 'metric': m} for t in expected for m in ('temperature', 'pressure') if (t, m) not in actual]
        prior = [m for m in maintenance if m['equipment_id'] == equipment and
                 start - timedelta(days=1) <= datetime.fromisoformat(m['end_time']) <= datetime.fromisoformat(run['start_time'])]
        ids = {m['maintenance_id'] for m in prior}
        results.append({
            'run': run, 'query_start': start.isoformat(), 'query_end': end.isoformat(),
            'measurements': selected, 'missing': missing,
            'limits': select('SELECT * FROM monitoring_limits WHERE equipment_id = ?', (equipment,)),
            'events': [e for e in events if e['equipment_id'] == equipment and datetime.fromisoformat(e['start_time']) < end and datetime.fromisoformat(e['end_time']) > start],
            'maintenance': prior, 'checks': [c for c in checks.values() if c['maintenance_id'] in ids]
        })
    return {'lot_id': lot_id, 'followup': followup, 'processes': results}


def export_inputs(product_ids: list[str], folder: str) -> None:
    '''권한을 확인한 제품의 wafer 수량만 실행용 CSV로 복사한다.'''
    os.makedirs(folder, exist_ok=True)
    rows = [r for product_id in product_ids for r in get_yield_records(product_id)['wafers']]
    if not rows:
        raise ValueError('내보낼 제품이 없습니다.')
    with open(os.path.join(folder, 'wafer_results.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_reference(filename: str) -> str:
    '''서버에 등록된 공통 참고 문서만 읽는다.'''
    allowed = {'data_guide.md', 'equipment.md', 'SOP-COM-01.md', 'SOP-ANOMALY-01.md', 'SOP-MAINT-01.md'}
    if filename not in allowed:
        raise ValueError('등록되지 않은 참고 자료입니다.')
    return Path(material_folder, 'documents', filename).read_text(encoding='utf-8')

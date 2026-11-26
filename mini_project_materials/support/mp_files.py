'''기본 제공: 파일 저장과 중복 없는 모의 전달 기록. 승인 판단은 노트북에서 작성한다.'''
import hashlib
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path


def save_report(folder: str, request_id: str, content: str) -> dict:
    '''요청 ID와 본문 해시로 버전 파일을 저장한다. 같은 내용의 재시도는 같은 파일을 사용한다.'''
    if not request_id or not all(c.isalnum() or c in '-_' for c in request_id):
        raise ValueError('요청 ID는 영문, 숫자, -와 _로 지정하세요.')
    revision = hashlib.sha256(content.encode('utf-8')).hexdigest()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f'{request_id}-{revision[:12]}.html')
    Path(path).write_text(content, encoding='utf-8')
    return {'report_path': path, 'revision': revision}


def record_delivery(folder: str, request_id: str, revision: str, recipient: str, body: str) -> dict:
    '''모의 전달을 한 번 기록한다. 외부 메일은 보내지 않는다.'''
    key = hashlib.sha256(f'{request_id}|{revision}|{recipient}'.encode()).hexdigest()
    os.makedirs(folder, exist_ok=True)
    with closing(sqlite3.connect(os.path.join(folder, 'deliveries.sqlite'))) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS deliveries (id TEXT PRIMARY KEY, created_at TEXT, recipient TEXT, revision TEXT, body TEXT)')
        cursor = conn.execute('INSERT OR IGNORE INTO deliveries VALUES (?, ?, ?, ?, ?)',
                              (key, datetime.now().astimezone().isoformat(), recipient, revision, body))
        conn.commit()
    return {'delivery_id': key, 'recipient': recipient, 'status': 'recorded' if cursor.rowcount else 'already_recorded'}


def read_report(folder: str, path: str, revision: str) -> str:
    '''보고서 폴더와 저장한 버전이 일치하는 본문만 반환한다.'''
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(Path(folder).resolve()) or resolved.suffix != '.html':
        raise ValueError('보고서 폴더의 HTML만 전달할 수 있습니다.')
    body = resolved.read_text(encoding='utf-8')
    if hashlib.sha256(body.encode('utf-8')).hexdigest() != revision:
        raise ValueError('보고서 버전이 변경되었습니다.')
    return body

# [13-10] 샌드박스 생성과 정리 함수 정의
import os
import sys
import uuid
import json
import time
import shutil
import importlib
import threading
from . import b13_sandbox as sandbox_runner
importlib.reload(sandbox_runner)
from .b13_sandbox import (
    AppContainer, acl, checked_path, current_identity, run_code,
    prepare_runtime, runtime_paths
)


# 실습 폴더 구성과 실제 경로를 확인해 잘못된 대상의 권한 변경을 막는다.
def _sandbox_paths(sandbox_folder):
    raw_root = os.path.abspath(sandbox_folder)
    root = os.path.realpath(raw_root)
    if os.path.normcase(raw_root) != os.path.normcase(root):
        raise ValueError('샌드박스 경로에는 링크나 연결 지점을 사용하지 않습니다.')
    if not os.path.isdir(root):
        raise ValueError('준비한 실습 전용 폴더를 지정하세요.')
    _check_links(root)
    return root


# 권한 변경이 다른 경로로 이어지지 않도록 연결 지점과 심볼릭 링크를 거부한다.
def _check_links(root):
    # ACL 설정이 링크를 따라 다른 자료에 적용되지 않도록 확인한다.
    for parent, dirs, files in os.walk(root, followlinks=False):
        for path in [parent, *(os.path.join(parent, name) for name in dirs + files)]:
            if os.lstat(path).st_file_attributes & 0x400:
                raise ValueError(f'확인 폴더의 연결 지점은 지원하지 않습니다: {path}')


# 허용 폴더가 기준 폴더 안에 있고 서로의 권한 범위를 넓히지 않는지 확인한다.
def _validate_folders(root, read_folders, write_folders, temp_folder):
    if not isinstance(read_folders, list) or not isinstance(write_folders, list):
        raise ValueError('읽기와 쓰기 폴더는 목록으로 지정하세요.')
    if not write_folders:
        raise ValueError('쓰기 폴더를 하나 이상 지정하세요.')
    folders = [checked_path(path, root)
               for path in read_folders + write_folders + [temp_folder]]
    control = os.path.normcase(os.path.join(root, '_runner'))
    normalized = [os.path.normcase(path) for path in folders]
    for path, normalized_path in zip(folders, normalized):
        if not os.path.isdir(path) or normalized_path == os.path.normcase(root):
            raise ValueError('기준 폴더 아래에 준비한 개별 폴더를 지정하세요.')
        if os.path.commonpath([normalized_path, control]) in (normalized_path, control):
            raise ValueError('실행기 내부 폴더는 입출력 대상으로 지정하지 않습니다.')
    for index, path in enumerate(normalized):
        for other in normalized[index + 1:]:
            if os.path.commonpath([path, other]) in (path, other):
                raise ValueError('읽기, 쓰기와 임시 폴더는 서로 겹치지 않게 지정하세요.')
    read_count = len(read_folders)
    return folders[:read_count], folders[read_count:-1], folders[-1]


# 실행을 마친 샌드박스의 권한과 프로필을 회수하고 생성한 전용 환경을 삭제한다.
def cleanup_sandbox(sandbox: dict) -> dict:
    '''managed 환경은 삭제하고 existing 환경과 실습 자료 및 결과 기록은 유지한다.'''
    started = time.perf_counter()
    if not sandbox['_lock'].acquire(blocking=False):
        raise RuntimeError('실행 중에는 샌드박스를 정리할 수 없습니다.')
    try:
        if sandbox['closed']:
            return {'already_closed': True, 'profile_removed': True,
                    'managed_environment_removed': sandbox['runtime_mode'] == 'managed'}
        # 정리가 시작되면 실패했더라도 다시 실행하지 않고 정리만 재시도한다.
        sandbox['state'] = 'closing'
        container = sandbox['_container']
        errors = []
        for path in list(reversed(sandbox['_runtime_grants'])):
            try:
                acl(path, path, '/remove:g', f'*{container.sid_text}')
                sandbox['_runtime_grants'].remove(path)
            except Exception as error:
                errors.append(str(error))
        try:
            root = _sandbox_paths(sandbox['root'])
            if sandbox['_root_granted']:
                acl(root, root, '/remove:g', f'*{container.sid_text}', '/T')
                sandbox['_root_granted'] = False
        except Exception as error:
            errors.append(str(error))
        if container is not None:
            try:
                container.close()
            except Exception as error:
                errors.append(str(error))
        if errors:
            raise RuntimeError('샌드박스 정리를 다시 실행하세요: ' + '; '.join(errors))

        # 이번 생성에서 소유한 세션 폴더만 삭제한다. 외부 가상환경 경로는 삭제하지 않는다.
        session = checked_path(sandbox['_session_folder'], sandbox['root'])
        expected = os.path.join(root, '_runner', 'sessions', sandbox['session_id'])
        if os.path.normcase(session) != os.path.normcase(expected):
            raise ValueError('삭제 대상이 이번 샌드박스의 세션 폴더와 다릅니다.')
        marker = sandbox['_marker']
        with open(marker, encoding='utf-8') as file:
            owner = json.load(file)
        if owner['session_id'] != sandbox['session_id']:
            raise ValueError('샌드박스 생성 기록이 일치하지 않습니다.')
        if os.path.isdir(session):
            _check_links(session)
            shutil.rmtree(session)
        os.remove(marker)
        sandbox['closed'] = True
        sandbox['state'] = 'closed'
        return {
            'already_closed': False,
            'profile_removed': True,
            'managed_environment_removed': sandbox['runtime_mode'] == 'managed',
            'records_preserved': os.path.isdir(sandbox['records_folder']),
            'seconds': round(time.perf_counter() - started, 3)
        }
    finally:
        sandbox['_lock'].release()


# Python 환경과 접근 권한을 한 번 준비하고 여러 실행에서 재사용할 샌드박스를 만든다.
def create_sandbox(sandbox_folder: str, *, read_folders: list[str],
                   write_folders: list[str], temp_folder: str,
                   runtime_mode: str = 'existing',
                   python_executable: str | None = None,
                   packages: list[str] | None = None) -> dict:
    '''생성 후 run_in_sandbox()로 실행하고 마지막에 cleanup_sandbox()로 정리한다.'''
    started = time.perf_counter()
    identity = current_identity()
    if identity['is_appcontainer']:
        raise RuntimeError('일반 Windows Python 환경에서 실행하세요.')
    root = _sandbox_paths(sandbox_folder)
    read_folders, write_folders, temp_folder = _validate_folders(
        root, read_folders, write_folders, temp_folder
    )
    if runtime_mode not in ('existing', 'managed'):
        raise ValueError('환경 방식은 existing 또는 managed입니다.')
    control = os.path.join(root, '_runner')
    os.makedirs(control, exist_ok=True)
    session_id = uuid.uuid4().hex
    marker = os.path.join(control, 'active_session.json')
    # 이미 사용 중인 샌드박스의 권한을 덮어쓰지 않는다.
    try:
        with open(marker, 'x', encoding='utf-8') as file:
            json.dump({'session_id': session_id}, file)
    except FileExistsError:
        raise RuntimeError('같은 폴더의 샌드박스를 먼저 cleanup_sandbox()로 정리하세요.') from None
    session = os.path.join(control, 'sessions', session_id)
    sandbox = {
        'root': root, 'session_id': session_id, 'runtime_mode': runtime_mode,
        'scripts_folder': os.path.join(session, 'scripts'),
        'records_folder': os.path.join(control, 'records'),
        'read_folders': read_folders, 'write_folders': write_folders,
        'temp_folder': temp_folder, 'closed': False, 'state': 'creating',
        '_session_folder': session, '_marker': marker, '_container': None,
        '_runtime_grants': [], '_root_granted': False, '_lock': threading.Lock()
    }
    try:
        os.makedirs(sandbox['scripts_folder'], exist_ok=True)
        os.makedirs(sandbox['records_folder'], exist_ok=True)
        runtime = prepare_runtime(
            session, mode=runtime_mode, python_executable=python_executable,
            packages=packages
        )
        sandbox['runtime'] = runtime
        sandbox['python'] = runtime['python']
        # 기존 환경이 자료 폴더의 권한 초기화에 포함되지 않도록 경로를 구분한다.
        python_paths = runtime_paths(runtime)
        if runtime_mode == 'existing':
            for path in python_paths:
                if os.path.splitdrive(root)[0].lower() != os.path.splitdrive(path)[0].lower():
                    continue
                if os.path.commonpath([os.path.normcase(root), os.path.normcase(path)]) in (
                        os.path.normcase(root), os.path.normcase(path)):
                    raise ValueError('기존 Python 환경과 샌드박스 자료 폴더는 분리하세요.')
        # 실습 전용 트리의 초기 권한 설정은 생성할 때 한 번만 수행한다.
        acl(root, root, '/inheritance:r', '/grant:r',
            f"*{identity['user_sid']}:(OI)(CI)F", '*S-1-5-18:(OI)(CI)F')
        for name in os.listdir(root):
            acl(os.path.join(root, name), root, '/reset', '/T')
        container = AppContainer().__enter__()
        sandbox['_container'] = container
        sandbox['_root_granted'] = True
        acl(root, root, '/grant', f'*{container.sid_text}:RX')
        folders = read_folders + write_folders + [temp_folder, sandbox['scripts_folder']]
        if runtime_mode == 'managed':
            folders.append(runtime['prefix'])
        for folder in folders:
            parent = os.path.dirname(folder)
            while parent != root:
                acl(parent, root, '/grant', f'*{container.sid_text}:RX')
                parent = os.path.dirname(parent)
        for folder in read_folders + [sandbox['scripts_folder']]:
            acl(folder, root, '/grant', f'*{container.sid_text}:(OI)(CI)RX', '/T')
        for folder in write_folders + [temp_folder]:
            acl(folder, root, '/grant', f'*{container.sid_text}:(OI)(CI)M', '/T')
        for path in python_paths:
            sandbox['_runtime_grants'].append(path)
            acl(path, path, '/grant', f'*{container.sid_text}:(OI)(CI)RX')
        sandbox['state'] = 'active'
        sandbox['creation_seconds'] = round(time.perf_counter() - started, 3)
        return sandbox
    except BaseException:
        cleanup_sandbox(sandbox)
        raise

# [13-11] 생성한 샌드박스의 코드 실행 함수 정의
# 준비한 환경과 권한을 재사용하고 각 실행의 프로세스만 종료 및 정리한다.
def run_in_sandbox(code: str, sandbox: dict, *, timeout: float = 5,
                   env: dict | None = None) -> dict:
    '''생성된 샌드박스에서 실행하며 프로필과 환경은 cleanup_sandbox()까지 유지한다.'''
    started = time.perf_counter()
    if not 0 < timeout <= 60:
        raise ValueError('실습의 실행 시간은 0초 초과, 60초 이하로 지정하세요.')
    if sandbox['closed'] or sandbox['state'] != 'active':
        raise RuntimeError('실행 가능한 샌드박스를 먼저 생성하세요.')
    if not sandbox['_lock'].acquire(blocking=False):
        raise RuntimeError('같은 샌드박스에서는 실행과 정리를 순서대로 수행하세요.')
    try:
        if sandbox['closed'] or sandbox['state'] != 'active':
            raise RuntimeError('정리된 샌드박스에서는 실행할 수 없습니다.')
        root = sandbox['root']
        temp_folder = sandbox['temp_folder']
        run_name = uuid.uuid4().hex
        script = os.path.join(sandbox['scripts_folder'], f'{run_name}.py')
        with open(script, 'w', encoding='utf-8') as file:
            file.write(code)
        environment = {
            'SystemRoot': os.environ['SystemRoot'],
            'WINDIR': os.environ['SystemRoot'],
            'LOCALAPPDATA': os.environ['LOCALAPPDATA'],
            'TEMP': temp_folder, 'TMP': temp_folder
        }
    
        extra_env = env or {}
        reserved = {key.upper() for key in environment}
    
        if any(key.upper() in reserved or '=' in key or '\0' in key
               or '\0' in value for key, value in extra_env.items()):
            raise ValueError('예약된 Windows 환경변수나 잘못된 환경변수 형식입니다.')
        
        environment.update(extra_env)
    
        result = run_code(
            sandbox['python'], script, [], root,
            environment, sandbox['records_folder'], run_name,
            sandbox['_container'], timeout,
            memory_limit_mb=512, process_limit=4
        )
        result['profile_removed'] = False
        result['run_id'] = run_name
        result['session_id'] = sandbox['session_id']
        result['record_folder'] = sandbox['records_folder']
        result['total_seconds'] = round(time.perf_counter() - started, 3)
        return result
    finally:
        sandbox['_lock'].release()

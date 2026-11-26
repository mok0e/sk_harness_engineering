# [13-9] Windows 실행 제어 파일 생성
'''Windows Python 코드 실행을 위한 AppContainer 보조 모듈.

기존 Python 환경은 설치 내용을 바꾸지 않고 임시 읽기 권한으로 사용한다.
샌드박스를 정리할 때 해당 AppContainer SID에 추가한 권한을 제거한다.
'''

import ctypes
from ctypes import wintypes as w
import json
import msvcrt
import os
import subprocess
import time
import uuid
import sys
import hashlib
from contextlib import contextmanager


k = ctypes.WinDLL('kernel32', use_last_error=True)
a = ctypes.WinDLL('advapi32', use_last_error=True)
u = ctypes.WinDLL('userenv', use_last_error=True)
p = ctypes.c_void_p
size = ctypes.c_size_t


# 프로세스 시작 옵션과 표준 입출력 핸들을 Windows에 전달한다.
class StartupInfo(ctypes.Structure):
    _fields_ = [
        ('cb', w.DWORD), ('reserved', w.LPWSTR), ('desktop', w.LPWSTR),
        ('title', w.LPWSTR), ('x', w.DWORD), ('y', w.DWORD),
        ('x_size', w.DWORD), ('y_size', w.DWORD),
        ('x_chars', w.DWORD), ('y_chars', w.DWORD), ('fill', w.DWORD),
        ('flags', w.DWORD), ('show', w.WORD), ('reserved_size', w.WORD),
        ('reserved_ptr', p), ('stdin', w.HANDLE),
        ('stdout', w.HANDLE), ('stderr', w.HANDLE)
    ]


# 기본 시작 정보에 AppContainer와 핸들 상속 설정을 추가한다.
class StartupInfoEx(ctypes.Structure):
    _fields_ = [('info', StartupInfo), ('attributes', p)]


# 생성된 프로세스와 주 스레드의 핸들 및 ID를 받는다.
class ProcessInfo(ctypes.Structure):
    _fields_ = [('process', w.HANDLE), ('thread', w.HANDLE),
                ('pid', w.DWORD), ('tid', w.DWORD)]


# 실행에 사용할 AppContainer SID와 추가 접근 권한을 지정한다.
class SecurityCapabilities(ctypes.Structure):
    _fields_ = [('sid', p), ('capabilities', p),
                ('count', w.DWORD), ('reserved', w.DWORD)]


# Job Object에 적용할 프로세스 수 등의 기본 제한을 담는다.
class BasicLimits(ctypes.Structure):
    _fields_ = [
        ('process_time', ctypes.c_longlong), ('job_time', ctypes.c_longlong),
        ('flags', w.DWORD), ('min_working_set', size), ('max_working_set', size),
        ('active_process_limit', w.DWORD), ('affinity', size),
        ('priority', w.DWORD), ('scheduling', w.DWORD)
    ]


# Windows의 Job Object 구조에 필요한 입출력 통계 필드를 정의한다.
class IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in
                ('read_ops', 'write_ops', 'other_ops', 'read_bytes',
                 'write_bytes', 'other_bytes')]


# 기본 제한과 프로세스별 메모리 제한을 함께 전달한다.
class ExtendedLimits(ctypes.Structure):
    _fields_ = [('basic', BasicLimits), ('io', IoCounters),
                ('process_memory', size), ('job_memory', size),
                ('peak_process_memory', size), ('peak_job_memory', size)]


# Job Object에 속한 프로세스의 누적 수와 남은 실행 수를 조회한다.
class JobAccounting(ctypes.Structure):
    _fields_ = [(name, ctypes.c_longlong) for name in
                ('user_time', 'kernel_time', 'period_user', 'period_kernel')]
    _fields_ += [(name, w.DWORD) for name in
                 ('page_faults', 'total_processes', 'active_processes',
                  'terminated_processes')]


# Windows API의 인자와 반환형을 지정해 Python에서 호출할 수 있게 한다.
def bind(dll, name, args, result=w.BOOL):
    function = getattr(dll, name)
    function.argtypes = args
    function.restype = result
    return function


close_handle = bind(k, 'CloseHandle', [w.HANDLE])
current_process = bind(k, 'GetCurrentProcess', [], w.HANDLE)
open_token = bind(a, 'OpenProcessToken', [w.HANDLE, w.DWORD, p])
token_info = bind(a, 'GetTokenInformation', [w.HANDLE, w.DWORD, p, w.DWORD, p])
sid_string = bind(a, 'ConvertSidToStringSidW', [p, p])
free_sid = bind(a, 'FreeSid', [p], p)
local_free = bind(k, 'LocalFree', [p], p)
create_profile = bind(u, 'CreateAppContainerProfile',
                      [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, p, w.DWORD, p], w.LONG)
delete_profile = bind(u, 'DeleteAppContainerProfile', [w.LPCWSTR], w.LONG)
init_attributes = bind(k, 'InitializeProcThreadAttributeList', [p, w.DWORD, w.DWORD, p])
update_attribute = bind(k, 'UpdateProcThreadAttribute',
                        [p, w.DWORD, size, p, size, p, p])
delete_attributes = bind(k, 'DeleteProcThreadAttributeList', [p], None)
create_process = bind(k, 'CreateProcessW',
                      [w.LPCWSTR, w.LPWSTR, p, p, w.BOOL, w.DWORD, p, w.LPCWSTR, p, p])
create_job = bind(k, 'CreateJobObjectW', [p, w.LPCWSTR], w.HANDLE)
set_job = bind(k, 'SetInformationJobObject', [w.HANDLE, w.DWORD, p, w.DWORD])
query_job = bind(k, 'QueryInformationJobObject', [w.HANDLE, w.DWORD, p, w.DWORD, p])
assign_job = bind(k, 'AssignProcessToJobObject', [w.HANDLE, w.HANDLE])
terminate_job = bind(k, 'TerminateJobObject', [w.HANDLE, w.UINT])
terminate_process = bind(k, 'TerminateProcess', [w.HANDLE, w.UINT])
resume_thread = bind(k, 'ResumeThread', [w.HANDLE], w.DWORD)
wait_process = bind(k, 'WaitForSingleObject', [w.HANDLE, w.DWORD], w.DWORD)
exit_code = bind(k, 'GetExitCodeProcess', [w.HANDLE, p])


# Windows API 호출이 실패하면 해당 시스템 오류를 예외로 전달한다.
def check(ok, operation):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error(), operation)


# Windows 보안 식별자(SID)를 접근 권한 명령에 쓸 문자열로 변환한다.
def sid_text(sid):
    text = w.LPWSTR()
    check(sid_string(sid, ctypes.byref(text)), 'ConvertSidToStringSidW')
    try:
        return text.value
    finally:
        local_free(ctypes.cast(text, p))


# 현재 프로세스의 사용자 SID, 관리자 권한과 AppContainer 여부를 조회한다.
def current_identity():
    token = w.HANDLE()
    check(open_token(current_process(), 8, ctypes.byref(token)), 'OpenProcessToken')
    try:
        is_container = w.DWORD()
        length = w.DWORD()
        check(token_info(token, 29, ctypes.byref(is_container), 4,
                         ctypes.byref(length)), 'TokenIsAppContainer')
        elevated = w.DWORD()
        check(token_info(token, 20, ctypes.byref(elevated), 4,
                         ctypes.byref(length)), 'TokenElevation')
        token_info(token, 1, None, 0, ctypes.byref(length))
        data = ctypes.create_string_buffer(length.value)
        check(token_info(token, 1, data, length, ctypes.byref(length)), 'TokenUser')
        user_sid = ctypes.cast(data, ctypes.POINTER(p))[0]
        return {'is_appcontainer': bool(is_container.value),
                'is_elevated': bool(elevated.value), 'user_sid': sid_text(user_sid)}
    finally:
        close_handle(token)


# 권한을 변경할 경로가 지정한 기준 폴더 안에 있는지 확인한다.
def checked_path(path, root):
    path = os.path.realpath(path)
    root = os.path.realpath(root)
    if os.path.commonpath([path, root]) != root:
        raise ValueError('확인 폴더 밖의 ACL은 변경하지 않습니다.')
    return path


# 기준 폴더 안의 대상에 icacls로 파일 접근 권한을 설정한다.
def acl(path, root, *options):
    path = checked_path(path, root)
    result = subprocess.run(
        ['icacls.exe', path, *options], capture_output=True, creationflags=0x08000000
    )
    if result.returncode:
        raise RuntimeError(f'icacls 실패: {path}: {result.stderr!r}')


# 지정한 Python에서 가상환경과 기반 Python의 실제 경로를 조회한다.
def inspect_python(python, *, require_venv=True):
    python = os.path.abspath(python)
    probe = ('import json,sys; print(json.dumps({'
             '"python":sys.executable,"prefix":sys.prefix,'
             '"base_prefix":sys.base_prefix,"version":sys.version}))')
    result = subprocess.run([python, '-I', '-B', '-X', 'utf8', '-c', probe],
                            capture_output=True, text=True, encoding='utf-8',
                            check=True, timeout=30, creationflags=0x08000000)
    info = json.loads(result.stdout)
    if require_venv and os.path.normcase(info['prefix']) == os.path.normcase(info['base_prefix']):
        raise ValueError('기존 환경에는 가상환경의 Python 실행 파일을 지정하세요.')
    if require_venv and not os.path.isfile(os.path.join(info['prefix'], 'pyvenv.cfg')):
        raise ValueError('현재 실행기는 venv 형식의 가상환경을 지원합니다.')
    return info


# 기존 가상환경을 선택하거나 패키지 목록에 맞는 전용 가상환경을 준비한다.
def prepare_runtime(control_folder, *, mode, python_executable=None, packages=None):
    if mode == 'existing':
        if packages is not None:
            raise ValueError('existing 방식에서는 packages를 지정하지 않습니다.')
        info = inspect_python(python_executable or sys.executable)
        return dict(info, mode=mode, reused=True)
    if mode != 'managed':
        raise ValueError('환경 방식은 existing 또는 managed입니다.')
    if not isinstance(packages, list) or not all(
            isinstance(item, str) and item.strip() and not item.startswith('-')
            for item in packages):
        raise ValueError('managed 방식에는 패키지 문자열 목록을 지정하세요.')
    base = inspect_python(python_executable or sys.executable, require_venv=False)
    specification = {'base_prefix': base['base_prefix'],
                     'version': base['version'], 'packages': packages}
    key = hashlib.sha256(json.dumps(specification, sort_keys=True).encode()).hexdigest()[:16]
    runtime = os.path.join(control_folder, 'environments', key)
    python = os.path.join(runtime, 'Scripts', 'python.exe')
    marker = os.path.join(runtime, 'prepared.json')
    if os.path.isfile(marker) and os.path.isfile(python):
        with open(marker, encoding='utf-8') as file:
            if json.load(file) == specification:
                return dict(inspect_python(python), mode=mode, reused=True)
    os.makedirs(runtime, exist_ok=True)
    commands = [[base['python'], '-I', '-m', 'venv', '--copies', runtime]]
    if packages:
        commands.append([python, '-I', '-m', 'pip', 'install',
                         '--disable-pip-version-check', '--no-input',
                         '--only-binary=:all:', *packages])
    # 설치는 호스트의 준비 단계에서만 수행하며, 실행 중에는 설치하지 않는다.
    log_path = os.path.join(runtime, 'prepare.log')
    with open(log_path, 'w', encoding='utf-8') as log:
        for command in commands:
            result = subprocess.run(command, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=180,
                                    creationflags=0x08000000)
            log.write(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError(f'환경 준비 실패. 설치 기록: {log_path}')
    with open(marker, 'w', encoding='utf-8') as file:
        json.dump(specification, file, ensure_ascii=False, indent=2)
    return dict(inspect_python(python), mode=mode, reused=False)


# 실행에 필요한 두 Python 경로를 확인한다.
def runtime_paths(runtime):
    info = inspect_python(runtime['python'])
    for key in ('prefix', 'base_prefix'):
        if os.path.normcase(info[key]) != os.path.normcase(runtime[key]):
            raise ValueError('준비 이후 Python 환경 경로가 변경됐습니다.')
    return list(dict.fromkeys([info['prefix'], info['base_prefix']]))


# 단일 실행을 감싸는 이전 호출부에서도 임시 읽기 권한을 사용할 수 있게 한다.
@contextmanager
def runtime_read_access(runtime, container):
    paths = runtime_paths(runtime)
    granted = []
    try:
        for path in paths:
            granted.append(path)
            # 기존 환경의 ACL을 초기화하지 않고 이번 SID의 읽기 권한만 추가한다.
            acl(path, path, '/grant', f'*{container.sid_text}:(OI)(CI)RX')
        yield
    finally:
        errors = []
        for path in reversed(granted):
            try:
                acl(path, path, '/remove:g', f'*{container.sid_text}')
            except Exception as error:
                errors.append(str(error))
        if errors:
            raise RuntimeError('Python 환경의 임시 권한 정리 실패: ' + '; '.join(errors))


# 여러 실행에서 재사용할 AppContainer 프로필의 생성과 정리를 관리한다.
class AppContainer:
    '''프로필을 생성한 뒤 close()를 호출할 때까지 유지한다.'''

    # 추가 capability 없이 임시 AppContainer 프로필을 만들고 SID를 준비한다.
    def __enter__(self):
        if getattr(self, 'sid', None):
            return self
        self.name = f'harness.sandbox.{uuid.uuid4().hex}'
        self.sid = p()
        hr = create_profile(self.name, 'Local sandbox', 'Temporary execution profile',
                            None, 0, ctypes.byref(self.sid))
        if hr < 0:
            raise OSError(f'CreateAppContainerProfile HRESULT=0x{hr & 0xffffffff:08x}')
        try:
            self.sid_text = sid_text(self.sid)
        except BaseException:
            delete_profile(self.name)
            free_sid(self.sid)
            raise
        return self

    # 프로필과 SID 메모리를 정리하며 반복 호출은 이미 끝난 정리를 유지한다.
    def close(self):
        if not getattr(self, 'sid', None):
            return
        hr = delete_profile(self.name)
        if hr < 0:
            raise OSError(f'프로필 정리 실패: {self.name}: 0x{hr & 0xffffffff:08x}')
        free_sid(self.sid)
        self.sid = None

    # with 문을 사용하는 호출부에서는 블록 종료 시 정리한다.
    def __exit__(self, *args):
        self.close()


# 지정한 Python을 제한된 Job에서 실행하고 출력, 종료 상태와 남은 프로세스 수를 반환한다.
def run_code(python, script, args, cwd, env, record_folder, name,
             container=None, timeout=5, *, memory_limit_mb=128, process_limit=4):
    '''자식 작업을 Job에 넣은 뒤 실행하며, 종료 시 남은 자식도 종료한다.

    container=None은 비교용 일반 실행이다. 강의에서 임의 코드를 실행하는
    도구에는 이 비교용 선택지를 노출하지 않는다.
    '''
    if timeout <= 0 or memory_limit_mb <= 0 or process_limit < 1:
        raise ValueError('시간과 메모리 제한은 양수, 프로세스 수 제한은 1 이상이어야 합니다.')
    os.makedirs(record_folder, exist_ok=True)
    output_path = os.path.join(record_folder, f'{name}.stdout.txt')
    error_path = os.path.join(record_folder, f'{name}.stderr.txt')
    job = create_job(None, None)
    check(job, 'CreateJobObjectW')
    process = ProcessInfo()
    attributes = None
    assigned = False
    started = time.monotonic()
    try:
        limits = ExtendedLimits()
        # Job 종료 시 자식도 종료하고, 프로세스 수와 프로세스별 메모리를 제한한다.
        limits.basic.flags = 0x2000 | 0x8 | 0x100
        limits.basic.active_process_limit = process_limit
        limits.process_memory = memory_limit_mb * 1024 * 1024
        check(set_job(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)), 'SetInformationJobObject')

        with open(os.devnull, 'rb') as stdin, open(output_path, 'wb') as stdout, open(error_path, 'wb') as stderr:
            handles = [msvcrt.get_osfhandle(file.fileno()) for file in (stdin, stdout, stderr)]
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            inherited = (w.HANDLE * 3)(*handles)
            # 표준 입출력 핸들만 상속하며 AppContainer 설정은 별도 속성으로 전달한다.
            count = 2 if container else 1
            length = size()
            init_attributes(None, count, 0, ctypes.byref(length))
            attributes = ctypes.create_string_buffer(length.value)
            check(init_attributes(attributes, count, 0, ctypes.byref(length)), 'InitializeProcThreadAttributeList')
            check(update_attribute(attributes, 0, 0x20002, inherited,
                                   ctypes.sizeof(inherited), None, None), 'Handle list')
            if container:
                capabilities = SecurityCapabilities(container.sid, None, 0, 0)
                check(update_attribute(attributes, 0, 0x20009, ctypes.byref(capabilities),
                                       ctypes.sizeof(capabilities), None, None), 'Security capabilities')

            startup = StartupInfoEx()
            startup.info.cb = ctypes.sizeof(startup)
            startup.info.flags = 0x100
            startup.info.stdin, startup.info.stdout, startup.info.stderr = handles
            startup.attributes = ctypes.cast(attributes, p)
            command = ctypes.create_unicode_buffer(subprocess.list2cmdline(
                [python, '-I', '-B', '-u', '-X', 'utf8', script, *args]
            ))
            environment = ctypes.create_unicode_buffer(
                '\0'.join(f'{key}={value}' for key, value in sorted(env.items())) + '\0\0'
            )
            # 일시 정지 상태로 생성해 제한을 먼저 적용하고, 숨김 창과 Unicode 환경을 사용한다.
            flags = 0x4 | 0x400 | 0x80000 | 0x08000000
            check(create_process(python, command, None, None, True, flags,
                                 environment, cwd, ctypes.byref(startup),
                                 ctypes.byref(process)), 'CreateProcessW')
            check(assign_job(job, process.process), 'AssignProcessToJobObject')
            assigned = True
            if resume_thread(process.thread) == 0xffffffff:
                raise ctypes.WinError(ctypes.get_last_error(), 'ResumeThread')
            state = wait_process(process.process, int(timeout * 1000))
            if state not in (0, 258):
                raise ctypes.WinError(ctypes.get_last_error(), 'WaitForSingleObject')
            timed_out = state == 258
            # 정상 종료 뒤에도 남은 자식 프로세스는 종료한다.
            check(terminate_job(job, 124 if timed_out else 0), 'TerminateJobObject')
            wait_process(process.process, 3000)
            accounting = JobAccounting()
            deadline = time.monotonic() + 3
            while True:
                check(query_job(job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting),
                                None), 'QueryInformationJobObject')
                if accounting.active_processes == 0 or time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
            code = w.DWORD()
            check(exit_code(process.process, ctypes.byref(code)), 'GetExitCodeProcess')
        with open(output_path, encoding='utf-8', errors='replace') as file:
            output = file.read()
        with open(error_path, encoding='utf-8', errors='replace') as file:
            error = file.read()
        return {'returncode': code.value, 'timed_out': timed_out,
                'seconds': round(time.monotonic() - started, 3),
                'active_processes_after': accounting.active_processes,
                'total_processes': accounting.total_processes,
                'stdout': output, 'stderr': error}
    finally:
        if process.process:
            if assigned:
                terminate_job(job, 125)
            else:
                terminate_process(process.process, 125)
            close_handle(process.process)
        if process.thread:
            close_handle(process.thread)
        if attributes:
            delete_attributes(attributes)
        close_handle(job)
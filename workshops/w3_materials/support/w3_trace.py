'''B09에서 사용한 트레이서와 호출 트리 출력 함수.'''

import json
from langchain_core.tracers.base import BaseTracer
from langchain_core.tracers.schemas import Run

class LocalTracer(BaseTracer):
    def __init__(self, file_path: str):
        super().__init__()
        self.file_path = file_path
        self.traces = []

    def _to_dict(self, run: Run) -> dict:
        data = run.model_dump()
        data['child_runs'] = [
            self._to_dict(child)
            for child in run.child_runs
        ]
        return data

    def _persist_run(self, run: Run) -> None:
        trace = self._to_dict(run)
        self.traces.append(trace)

        with open(self.file_path, 'a', encoding='utf-8') as f:
            f.write(
                json.dumps(trace, ensure_ascii=False, default=str) + '\n'
            )

runs = []

def show_runs(run: dict, depth: int = 0):
    run_index = len(runs)
    runs.append(run)

    start_time = run['start_time']
    end_time = run.get('end_time')

    if end_time is not None:
        duration = f'{(end_time - start_time).total_seconds():.3f}초'
    else:
        duration = '종료 기록 없음'

    status = '오류' if run.get('error') else '완료'
    indent = '    ' * depth

    print(
        f"{indent}[{run_index}] {run['name']} "
        f"({run['run_type']}) / {status} / {duration}"
    )

    for child in run.get('child_runs', []):
        show_runs(child, depth + 1)

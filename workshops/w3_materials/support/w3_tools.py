'''기본 제공: MES와 FDC 조회 도구. 로컬과 Agent Server에서 함께 사용.'''

from langchain_core.tools import tool
from . import w3_data


@tool
def get_mes_history(lot_id: str) -> list[dict]:
    '''lot의 MES 처리 이력을 조회하는 도구
    제품, 공정 순서, 설비와 처리 시간을 확인할 때 사용하세요.

    입력 매개변수
     - lot_id: str, 조회할 lot ID
    '''
    return w3_data.get_mes_history(lot_id)


@tool
def get_fdc_records(equipment_id: str, start_time: str, end_time: str) -> dict:
    '''설비의 FDC 측정 요약과 이벤트를 조회하는 도구
    MES에서 확인한 설비와 조회 시간으로 측정값, 이벤트와 기록 누락을 확인하세요.

    입력 매개변수
     - equipment_id: str, 설비 ID
     - start_time: str, 시작 시각(포함), 시간대 포함 ISO 8601
     - end_time: str, 종료 시각(제외), 시간대 포함 ISO 8601
    '''
    return w3_data.get_fdc_records(equipment_id, start_time, end_time)


@tool
def read_reference(filename: str) -> str:
    '''설비 설명과 데이터 조회 기준을 읽는 도구
    equipment.md와 data_guide.md를 읽어 조회 조건과 해석 기준을 확인하세요.

    입력 매개변수
     - filename: str, equipment.md 또는 data_guide.md
    '''
    return w3_data.read_reference(filename)

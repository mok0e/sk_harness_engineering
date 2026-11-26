import os
import sys

from fastmcp import FastMCP

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from w3_materials.support import w3_data

mcp = FastMCP('mes-fdc-review')


@mcp.tool()
def get_mes_history(lot_id: str) -> list[dict]:
    '''lot의 제품, 공정 순서, 설비와 처리 시간을 조회'''
    return w3_data.get_mes_history(lot_id)


@mcp.tool()
def get_fdc_records(equipment_id: str, start_time: str, end_time: str) -> dict:
    '''시간대가 포함된 시작(포함)과 종료(제외) 시각으로 설비의 측정 요약, 이벤트와 누락 조회'''
    return w3_data.get_fdc_records(equipment_id, start_time, end_time)


@mcp.resource('mesfdc://reference/equipment')
def equipment_info() -> str:
    '''설비와 측정 항목 설명'''
    return w3_data.read_reference('equipment.md')


@mcp.resource('mesfdc://reference/data-guide')
def data_guide() -> str:
    '''MES와 FDC의 시간 범위 및 데이터 해석 기준'''
    return w3_data.read_reference('data_guide.md')


@mcp.prompt()
def review_lot(lot_id: str, window_minutes: int = 0) -> str:
    '''lot의 처리 이력과 전후 지정 시간의 설비 기록을 함께 검토'''
    if window_minutes < 0:
        raise ValueError('전후 시간은 0 이상이어야 합니다.')
    path = os.path.join(w3_data.material_folder, 'prompts', 'review_lot.txt')
    with open(path, encoding='utf-8') as f:
        request = f.read().format(lot_id=lot_id, window_minutes=window_minutes)
    return ('이 서버의 Resource에서 설비 설명과 데이터 조회 기준을 읽고, '
            'MES와 FDC 조회 Tool을 사용해줘.\n\n' + request)


if __name__ == '__main__':
    mcp.run(transport='http', host='127.0.0.1', port=8003)

'''기본 제공: 미니프로젝트 자료를 제공하는 로컬 MCP 서버.'''
import sys
from pathlib import Path
from fastmcp import FastMCP

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mp_data

mcp = FastMCP('process-anomaly')


@mcp.tool()
def get_yield_records(product_id: str) -> dict:
    '''제품의 lot별 수율, wafer 검사 수량과 불합격 유형을 조회'''
    return mp_data.get_yield_records(product_id)


@mcp.tool()
def get_process_records(lot_id: str, window_minutes: int = 0, followup: bool = False) -> dict:
    '''lot의 공정, 처리 전후 FDC와 정비 기록 조회. window_minutes는 전후 분, followup은 MP-FU01 반영 여부.'''
    return mp_data.get_process_records(lot_id, window_minutes, followup)


def register_reference(filename: str):
    '''W3의 목록 조회로 확인할 수 있게 문서별 고정 URI를 등록한다.'''
    def read() -> str:
        return mp_data.read_reference(filename)
    mcp.resource(f'process://reference/{filename}', name=filename)(read)


for filename in ('data_guide.md', 'equipment.md', 'SOP-COM-01.md',
                 'SOP-ANOMALY-01.md', 'SOP-MAINT-01.md'):
    register_reference(filename)


@mcp.prompt()
def analyze_product(product_id: str) -> str:
    '''선택한 제품의 수율과 공정 기록을 검토하는 요청'''
    return f'''{product_id}의 lot별 수율과 불합격 유형을 비교하고 관련 공정 기록을 검토해줘.
process://reference/SOP-ANOMALY-01.md와 process://reference/SOP-MAINT-01.md의 기준을 참고해줘.
확인된 사실, 원인 후보와 미확인 사항을 구분하고 근거를 HTML 보고서로 정리해줘.'''


if __name__ == '__main__':
    mcp.run(transport='http', host='127.0.0.1', port=8004)

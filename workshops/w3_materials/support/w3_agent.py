"""기본 제공: 같은 조회 도구와 작성한 지침을 Agent Server에 연결."""
import os
import sys

from langchain_openai import ChatOpenAI
from deepagents import create_deep_agent

server_folder = os.path.dirname(os.path.abspath(__file__))
base_folder = os.path.dirname(server_folder)
sys.path.insert(0, base_folder)

from w3_materials.support.w3_tools import get_mes_history, get_fdc_records, read_reference

# 로컬 실습과 같은 모델 설정. 모델을 바꾸면 이 설정도 맞춘다.
llm = ChatOpenAI(model='gpt-6-luna', reasoning_effort='low')

with open(os.path.join(server_folder, 'review_prompt.txt'), encoding='utf-8') as f:
    review_prompt = f.read()

agent = create_deep_agent(
    model=llm,
    system_prompt=review_prompt,
    tools=[get_mes_history, get_fdc_records, read_reference]
)

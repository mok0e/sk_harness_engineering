from fastmcp import Client
from langchain_core.tools import tool
from httpx import TransportError


def is_transient_error(error: Exception) -> bool:
    '''통신 오류와 FastMCP가 감싼 원인 예외만 재시도 대상으로 판단한다.'''
    errors = (TimeoutError, ConnectionError, TransportError)
    return isinstance(error, errors) or isinstance(error.__cause__, errors)

@tool
async def list_mcp_capabilities() -> list[dict]:
    '''연결된 MCP 서버의 기능 목록을 조회하는 도구
    서버의 Tool, Resource와 Prompt를 안내할 때 사용하세요.
    '''
    items = []
    for server, address in mcp_servers.items():
        async with Client(address) as client:
            tools = await client.list_tools()
            resources = await client.list_resources()
            prompts = await client.list_prompts()

        items.append({
            'server': server,
            'tools': [item.model_dump(mode='json') for item in tools],
            'resources': [item.model_dump(mode='json') for item in resources],
            'prompts': [item.model_dump(mode='json') for item in prompts]
        })

    return items


@tool
async def read_mcp_resource(
    server: str, uri: str
) -> str:
    '''MCP 서버의 텍스트 자료를 읽는 도구
    기능 목록에서 확인한 서버 이름과 URI로 본문을 읽을 때 사용하세요.

    입력 매개변수
     - server: str, 문자열, 기능 목록에 표시된 서버 이름
     - uri: str, 문자열, 기능 목록에 표시된 URI
    '''
    async with Client(mcp_servers[server]) as client:
        contents = await client.read_resource(uri)

    if any(not hasattr(content, 'text') for content in contents):
        raise ValueError(
            '이 실습에서는 텍스트 Resource만 처리합니다.'
        )

    return '\n\n'.join(content.text for content in contents)


@tool
async def get_mcp_prompt(
    server: str, name: str, arguments: dict[str, str]
) -> list[dict]:
    '''MCP 서버의 요청 템플릿을 가져오는 도구
    사용자가 선택한 Prompt의 작업 지침을 가져올 때 사용하세요.

    입력 매개변수
     - server: str, 문자열, 기능 목록에 표시된 서버 이름
     - name: str, 문자열, 기능 목록에 표시된 Prompt 이름
     - arguments: dict, Prompt의 입력 인자 이름과 문자열 값
    '''
    async with Client(mcp_servers[server]) as client:
        prompt_result = await client.get_prompt(
            name,
            arguments=arguments
        )

    messages = []
    for message in prompt_result.messages:
        if message.content.type != 'text':
            raise ValueError(
                '이 실습에서는 텍스트 Prompt만 처리합니다.'
            )

        messages.append({
            'role': message.role,
            'content': message.content.text
        })

    return messages

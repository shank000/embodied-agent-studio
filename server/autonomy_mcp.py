"""A task-owned, authenticated loopback MCP endpoint using the official SDK."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
import hmac
import json
import secrets
import socket

from mcp.server import Server
from mcp.types import CallToolResult, ListToolsResult, Tool
import uvicorn

from .uni_context_media import normalize_mcp_result


class TaskServer(uvicorn.Server):
    @contextmanager
    def capture_signals(self):
        # The workbench process owns OS signals, not an individual experiment.
        yield


@asynccontextmanager
async def robot_endpoint(session, *, token=None, tool_names=None):
    token = token or secrets.token_urlsafe(32)
    active = True
    definitions = {item['name']: item for item in session.tools()
                   if tool_names is None or item['name'] in tool_names}

    async def listing(ctx, params):
        return ListToolsResult(tools=[Tool.model_validate(item) for item in definitions.values()])

    async def calling(ctx, params):
        name, arguments = params.name, params.arguments or {}
        if not active:
            result = {'isError': True, 'content': [{'type': 'text', 'text': 'This task has stopped.'}]}
        elif tool_names is not None and name not in definitions:
            result = {'isError': True, 'content': [{'type': 'text', 'text': 'Tool unavailable for this task.'}]}
        else:
            # The gateway's Pydantic contracts validate and archive every attempt,
            # including unknown tools and invalid arguments, against the budget.
            result = await session.call(name, arguments)
        return CallToolResult.model_validate(normalize_mcp_result(result))

    sdk = Server('EmbodiWorks robot', on_list_tools=listing, on_call_tool=calling,
                 get_tool_input_schema=lambda name: definitions.get(name, {}).get('inputSchema'))
    sdk_app = sdk.streamable_http_app(json_response=True, stateless_http=True,
                                    host='127.0.0.1', max_request_body_size=4*1024*1024)

    async def app(scope, receive, send):
        if scope['type'] == 'http':
            headers = dict(scope.get('headers', []))
            supplied = headers.get(b'authorization', b'').decode('latin1')
            if not active or not hmac.compare_digest(supplied, 'Bearer ' + token):
                await send({'type': 'http.response.start', 'status': 401, 'headers': [(b'content-type', b'text/plain')]})
                await send({'type': 'http.response.body', 'body': b'Unauthorized robot session'})
                return
            if scope.get('path') == '/_tieract/session' and hasattr(session, 'turn_status'):
                if scope.get('method') != 'GET':
                    await send({'type': 'http.response.start', 'status': 405, 'headers': []})
                    await send({'type': 'http.response.body', 'body': b''})
                    return
                status = await asyncio.to_thread(session.turn_status)
                await send({'type': 'http.response.start', 'status': 200,
                            'headers': [(b'content-type', b'application/json'), (b'cache-control', b'no-store')]})
                await send({'type': 'http.response.body', 'body': json.dumps(status).encode()})
                return
        await sdk_app(scope, receive, send)

    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    server = TaskServer(uvicorn.Config(app, log_level='error', access_log=False,
                                     timeout_graceful_shutdown=2))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError('机器人 MCP 服务未能启动。')
                await asyncio.sleep(.01)
        yield f'http://127.0.0.1:{port}/mcp', token
    finally:
        active = False
        try:
            await session.close()
        finally:
            server.should_exit = True
            try:
                await asyncio.wait_for(asyncio.shield(task), 4)
            except TimeoutError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            finally:
                sock.close()

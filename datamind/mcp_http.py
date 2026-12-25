"""Streamable HTTP transport for the DataMind MCP server.

Single-tenant deployment: one process serves one ``DATAMIND_PROFILE``, so the
process-level environment variables read by :mod:`datamind.mcp` stay valid and
no request-scoped context plumbing is required.

No business logic lives here. Every JSON-RPC message is forwarded to the same
``handle_async`` dispatcher the stdio transport uses, so both transports always
expose identical tools and behaviour.

Endpoints
---------
``POST   /mcp``         JSON-RPC in, JSON (or single-event SSE) out.
``GET    /mcp``         405 — this server never pushes unsolicited messages.
``DELETE /mcp``         204 — sessions are stateless, nothing to tear down.
``GET    /mcp/health``  Liveness probe, safe to expose internally.

Auth is opt-in: set ``DATAMIND_MCP_TOKEN`` and every request must carry
``Authorization: Bearer <token>``. Leave it unset for trusted networks.
"""
from __future__ import annotations

import json
import os
import uuid

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from datamind import __version__
from datamind.mcp import handle_async

MAX_BODY = 16 * 1024 * 1024

router = APIRouter()


def _token() -> str:
    """Read the shared secret on every request so ops can rotate it live."""
    return os.environ.get('DATAMIND_MCP_TOKEN', '').strip()


def _authorized(request: Request) -> bool:
    expected = _token()
    if not expected:
        return True
    header = request.headers.get('authorization', '')
    if not header.startswith('Bearer '):
        return False
    return header[7:].strip() == expected


def _rpc_error(code: int, message: str, request_id=None) -> dict:
    return {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': code, 'message': message}}


def _unauthorized() -> JSONResponse:
    return JSONResponse(_rpc_error(-32001, 'Unauthorized'), status_code=401,
                        headers={'WWW-Authenticate': 'Bearer'})


@router.post('/mcp')
async def mcp_post(request: Request):
    if not _authorized(request):
        return _unauthorized()

    raw = await request.body()
    if not raw.strip():
        return JSONResponse(_rpc_error(-32700, 'Empty request body'), status_code=400)
    if len(raw) > MAX_BODY:
        return JSONResponse(_rpc_error(-32600, 'Request body too large'), status_code=413)

    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(_rpc_error(-32700, 'Parse error'), status_code=400)

    headers: dict[str, str] = {}
    if isinstance(payload, dict) and payload.get('method') == 'initialize':
        headers['Mcp-Session-Id'] = uuid.uuid4().hex

    if isinstance(payload, list):
        if not payload:
            return JSONResponse(_rpc_error(-32600, 'Empty batch'), status_code=400)
        results = []
        for message in payload:
            if not isinstance(message, dict):
                results.append(_rpc_error(-32600, 'Invalid Request'))
                continue
            response = await handle_async(message)
            if response is not None:
                results.append(response)
        if not results:
            return Response(status_code=202, headers=headers)
        return JSONResponse(results, headers=headers)

    if not isinstance(payload, dict):
        return JSONResponse(_rpc_error(-32600, 'Invalid Request'), status_code=400)

    response = await handle_async(payload)
    if response is None:
        return Response(status_code=202, headers=headers)

    accept = request.headers.get('accept', '')
    if 'text/event-stream' in accept and 'application/json' not in accept:
        body = 'event: message\ndata: ' + json.dumps(response, ensure_ascii=False, default=str) + '\n\n'
        return Response(content=body, media_type='text/event-stream', headers=headers)
    return JSONResponse(response, headers=headers)


@router.get('/mcp')
async def mcp_get(request: Request):
    if not _authorized(request):
        return _unauthorized()
    return JSONResponse(
        _rpc_error(-32000, 'Server-initiated streams are not supported; use POST /mcp'),
        status_code=405, headers={'Allow': 'POST, DELETE'})


@router.delete('/mcp')
async def mcp_delete(request: Request):
    if not _authorized(request):
        return _unauthorized()
    return Response(status_code=204)


@router.get('/mcp/health')
async def mcp_health() -> dict:
    return {
        'status': 'ok',
        'server': 'datamind-context',
        'version': __version__,
        'transport': 'streamable-http',
        'profile': os.environ.get('DATAMIND_PROFILE'),
        'data_root': os.environ.get('DATAMIND_DATA_ROOT'),
        'surfaces': os.environ.get('DATAMIND_ENABLED_SURFACES'),
        'auth': bool(_token()),
    }


def build_app() -> FastAPI:
    """Standalone MCP-only ASGI app (no chat UI, no Codex host)."""
    app = FastAPI(
        title='DataMind MCP',
        version=__version__,
        description='Streamable HTTP transport for the DataMind data layer.',
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=['*'],
        allow_methods=['*'],
        allow_headers=['*'],
        expose_headers=['Mcp-Session-Id'],
    )
    app.include_router(router)
    return app


def main():
    import uvicorn
    host = os.environ.get('DATAMIND_MCP_HOST', '127.0.0.1')
    port = int(os.environ.get('DATAMIND_MCP_PORT', '8765'))
    uvicorn.run(build_app(), host=host, port=port, log_level='info')


if __name__ == '__main__':
    main()

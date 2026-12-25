"""End-to-end verification for the DataMind Streamable HTTP MCP endpoint.

Run:
    python scripts/verify_mcp_http.py

Covers protocol handshake, tool discovery, a real data-layer call cycle,
auth enforcement, and the stdio transport regression. Exits non-zero on failure.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(tempfile.gettempdir()) / 'datamind-mcp-verify'

os.environ.setdefault('DATAMIND_PROFILE', 'default')
os.environ.setdefault('DATAMIND_DATA_ROOT', str(DATA_DIR))
os.environ.setdefault('DATAMIND_ENABLED_SURFACES', '["kb","db","graph"]')

sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from datamind.mcp_http import build_app  # noqa: E402

ACCEPT = {'Accept': 'application/json, text/event-stream'}
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    results.append((name, ok, detail))
    print(f'[{"PASS" if ok else "FAIL"}] {name}' + (f'  {detail}' if detail else ''))


def rpc(client: TestClient, payload, headers=None):
    return client.post('/mcp', json=payload, headers=headers or ACCEPT)


def main() -> int:
    import importlib.util

    required = ['anthropic', 'anyio', 'chromadb', 'fastapi', 'filelock', 'httpx',
                'jsonschema', 'networkx', 'openpyxl', 'pydantic', 'pydantic_settings',
                'pypdf', 'docx', 'multipart', 'pptx', 'rank_bm25', 'rich',
                'sqlalchemy', 'sqlglot', 'typer', 'uvicorn']
    missing = [m for m in required if importlib.util.find_spec(m) is None]
    check('dependencies installed', not missing,
          'missing: ' + ', '.join(missing) if missing else 'all present')

    shutil.rmtree(DATA_DIR, ignore_errors=True)
    client = TestClient(build_app())

    r = client.get('/mcp/health')
    body = r.json() if r.status_code == 200 else {}
    check('health endpoint', r.status_code == 200 and body.get('status') == 'ok',
          f"{r.status_code} transport={body.get('transport')}")

    r = rpc(client, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                     'params': {'protocolVersion': '2025-06-18', 'capabilities': {}}})
    init = r.json().get('result', {}) if r.status_code == 200 else {}
    check('initialize handshake',
          r.status_code == 200 and init.get('protocolVersion') == '2025-06-18'
          and init.get('serverInfo', {}).get('name') == 'datamind-context',
          f"session={r.headers.get('mcp-session-id')}")

    r = rpc(client, {'jsonrpc': '2.0', 'method': 'notifications/initialized'})
    check('notification returns 202', r.status_code == 202, f'{r.status_code}')

    r = rpc(client, {'jsonrpc': '2.0', 'id': 2, 'method': 'ping'})
    check('ping', r.status_code == 200 and r.json().get('result') == {}, f'{r.status_code}')

    r = rpc(client, {'jsonrpc': '2.0', 'id': 3, 'method': 'no/such/method'})
    err = r.json().get('error', {})
    check('unknown method rejected', err.get('code') == -32601, str(err.get('code')))

    r = rpc(client, {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/list'})
    tools = r.json().get('result', {}).get('tools', [])
    names = {t['name'] for t in tools}
    check('tools/list returns tools', r.status_code == 200 and len(tools) > 0,
          f'{len(tools)} tools')
    check('core tools present',
          {'datamind_operation_begin', 'datamind_operation_close'} <= names)
    check('all tools namespaced', all(n.startswith('datamind_') for n in names))

    r = rpc(client, {'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call',
                     'params': {'name': 'datamind_operation_begin',
                                'arguments': {'mode': 'read', 'pin_workspace': False}}})
    payload = r.json().get('result', {})
    op_id = payload.get('structuredContent', {}).get('operation_id')
    check('tools/call reaches data layer', bool(op_id), f'operation_id={op_id}')

    if op_id:
        r = rpc(client, {'jsonrpc': '2.0', 'id': 6, 'method': 'tools/call',
                         'params': {'name': 'datamind_operation_close',
                                    'arguments': {'operation_id': op_id}}})
        closed = r.json().get('result', {}).get('structuredContent', {}).get('closed')
        check('operation lifecycle closes', closed is True, str(closed))

    r = rpc(client, {'jsonrpc': '2.0', 'id': 14, 'method': 'tools/call',
                     'params': {'name': 'datamind_operation_begin',
                                'arguments': {'mode': 'read', 'pin_workspace': False}}})
    probe_op = r.json().get('result', {}).get('structuredContent', {}).get('operation_id')
    if probe_op:
        r = rpc(client, {'jsonrpc': '2.0', 'id': 15, 'method': 'tools/call',
                         'params': {'name': 'datamind_kb_count',
                                    'arguments': {'operation_id': probe_op}}})
        body = r.json().get('result', {})
        text = (body.get('content') or [{}])[0].get('text', '')
        broken = 'ModuleNotFoundError' in text or 'ImportError' in text
        check('data-surface tool can assemble', not broken,
              text[:90] if broken else 'assembled')
        rpc(client, {'jsonrpc': '2.0', 'id': 16, 'method': 'tools/call',
                     'params': {'name': 'datamind_operation_close',
                                'arguments': {'operation_id': probe_op}}})

    r = rpc(client, {'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
                     'params': {'name': 'datamind_does_not_exist', 'arguments': {}}})
    check('unknown tool returns isError',
          r.json().get('result', {}).get('isError') is True)

    r = rpc(client, [{'jsonrpc': '2.0', 'id': 8, 'method': 'ping'},
                     {'jsonrpc': '2.0', 'id': 9, 'method': 'ping'}])
    batch = r.json()
    check('batch request', isinstance(batch, list) and len(batch) == 2,
          f'{len(batch) if isinstance(batch, list) else type(batch).__name__} items')

    r = rpc(client, {'jsonrpc': '2.0', 'id': 10, 'method': 'ping'},
            headers={'Accept': 'text/event-stream'})
    check('sse-only accept', r.headers.get('content-type', '').startswith('text/event-stream'))

    check('GET /mcp rejected', client.get('/mcp', headers=ACCEPT).status_code == 405)
    check('DELETE /mcp accepted', client.delete('/mcp', headers=ACCEPT).status_code == 204)

    os.environ['DATAMIND_MCP_TOKEN'] = 'verify-token'
    try:
        r = rpc(client, {'jsonrpc': '2.0', 'id': 11, 'method': 'ping'})
        check('auth rejects missing token', r.status_code == 401, f'{r.status_code}')
        r = rpc(client, {'jsonrpc': '2.0', 'id': 12, 'method': 'ping'},
                headers={**ACCEPT, 'Authorization': 'Bearer wrong'})
        check('auth rejects wrong token', r.status_code == 401, f'{r.status_code}')
        r = rpc(client, {'jsonrpc': '2.0', 'id': 13, 'method': 'ping'},
                headers={**ACCEPT, 'Authorization': 'Bearer verify-token'})
        check('auth accepts valid token', r.status_code == 200, f'{r.status_code}')
    finally:
        del os.environ['DATAMIND_MCP_TOKEN']

    lines = '\n'.join([
        json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                    'params': {'protocolVersion': '2025-06-18'}}),
        json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}),
    ]) + '\n'
    proc = subprocess.run([sys.executable, '-m', 'datamind.mcp'], input=lines,
                          capture_output=True, text=True, cwd=str(ROOT), timeout=120)
    out = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    stdio_ok = len(out) == 2 and '"result"' in out[0] and '"result"' in out[1]
    check('stdio transport regression', stdio_ok, f'{len(out)} responses')

    for _ in range(3):
        shutil.rmtree(DATA_DIR, ignore_errors=True)
        if not DATA_DIR.exists():
            break
    if DATA_DIR.exists():
        print(f'note: {DATA_DIR} could not be removed (file handle still open)')

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print('\n' + '=' * 60)
    print(f'RESULT: {passed}/{total} passed')
    if passed != total:
        print('FAILED:')
        for name, ok, detail in results:
            if not ok:
                print(f'  - {name}  {detail}')
    print('=' * 60)
    return 0 if passed == total else 1


if __name__ == '__main__':
    raise SystemExit(main())

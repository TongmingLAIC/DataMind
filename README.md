# DataMind MCP 服务部署说明

本目录是 `DataMind` 的 MCP 服务化版本。  
在原 `DataMind` 基础上修改，增加 HTTP 传输层。


## 一、环境准备

需要 Python 3.11+。依赖与原版一致，共 21 个。

**首次部署**：

The standalone [DataMind Graph plugin](./plugins/datamind-graph/) provides a GraphRAG-only setup.

```bash
cd D:\path\to\datamind-mcp
pip install -e .
```

装完确认当前 `python` 指向的是装好依赖的环境：
```bash
python -c "import chromadb, fastapi, uvicorn, jsonschema, sqlglot, pypdf; print('ok')"
```
输出 `ok` 即就绪。



## 二、启动

### 2.1 Windows PowerShell



```powershell
# 切到项目目录（替换为实际路径）
cd D:\datamind-mcp

$env:DATAMIND_PROFILE           = "default"
$env:DATAMIND_DATA_ROOT         = "D:\datamind-data"
$env:DATAMIND_ENABLED_SURFACES  = '["kb","db","graph"]'
$env:DATAMIND_MCP_HOST          = "0.0.0.0"
$env:DATAMIND_MCP_PORT          = "8765"

python -m datamind.mcp_http
```


### 2.2 Linux / macOS / Git Bash

```bash
cd /path/to/datamind-mcp

export DATAMIND_PROFILE=default
export DATAMIND_DATA_ROOT=/data/datamind
export DATAMIND_ENABLED_SURFACES='["kb","db","graph"]'
export DATAMIND_MCP_HOST=0.0.0.0
export DATAMIND_MCP_PORT=8765

python -m datamind.mcp_http
```

### 2.3 与原版 Web 界面同进程

```bash
python -m uvicorn datamind.server:app --host 0.0.0.0 --port 8000
```

此时 `/mcp` 与 `/api/*` 共用同一进程。

启动成功后端点：`http://<host>:8765/mcp`



## 三、配置项

| 变量                          | 必填 | 说明                                     |
| --------------------------- | -- | -------------------------------------- |
| `DATAMIND_PROFILE`          | 是  | 空间名。一个进程只服务一个空间                        |
| `DATAMIND_DATA_ROOT`        | 是  | 数据根目录                                  |
| `DATAMIND_ENABLED_SURFACES` | 是  | 暴露的数据面，JSON 数组，如 `["kb","db","graph"]` |
| `DATAMIND_MCP_HOST`         | 否  | 监听地址，默认 `127.0.0.1`                    |
| `DATAMIND_MCP_PORT`         | 否  | 监听端口，默认 `8765`                         |
| `DATAMIND_MCP_TOKEN`        | 否  | 设置后强制 Bearer 鉴权                        |



## 四、客户端接入

OpenClaw 系（Co-Claw 等）：

```bash
openclaw mcp add datamind \
  --url http://<服务地址>:8765/mcp \
  --transport streamable-http \
  --include 'datamind_*'
```

启用鉴权时追加：

```bash
  --header 'Authorization=Bearer <token>'
```

配置文件写法：

```json5
{
  mcp: {
    servers: {
      datamind: {
        url: "http://<服务地址>:8765/mcp",
        transport: "streamable-http",
        enabled: true,
        toolFilter: { include: ["datamind_*"] }
      }
    }
  }
}
```

## 五、注意事项

**1. `DATAMIND_ENABLED_SURFACES` 必须显式设置。**  
不设置时会把所有数据面的工具全部暴露，包括尚未配置数据源的面，客户端会看到一堆调用即报错的工具。  
设成 `["kb","db","graph"]` 时约 39 个工具，不设时约 46 个。

**2. 端口占用。**  
启动前确认端口空闲，或直接用 `DATAMIND_MCP_PORT` 换一个。

**3. 单用户。**  
一个进程只服务一个 `DATAMIND_PROFILE`。需要多个空间必须起多个进程，不能在同一进程内切换。

**4. 单实例部署。**  
workspace 使用文件锁与 SQLite 事务，仅支持单机单实例，不能水平扩展或多副本负载均衡。

**5. 会话不校验。**  
`initialize` 会返回 `Mcp-Session-Id`，但服务端不校验它。客户端带或不带都能正常工作。  
如果对接的客户端强制要求服务端校验会话，需要另行调整。

**6. 性能。**  
每次工具调用都会重建一次数据层连接，单次 `operation_begin` 实测约 0.4 秒。  
高频调用场景下需要改成常驻连接池。

**7. 鉴权默认关闭。**  
`DATAMIND_MCP_TOKEN` 未设置时所有请求放行。对外网或不可信网络暴露前必须设置该变量。

**8. 只支持 tools。**  
不支持 MCP 的 resources、prompts、sampling，与原版 stdio 一致。

**9. 服务端不主动推送。**  
`GET /mcp` 返回 405。DataMind 是纯请求响应模型，不需要服务端发起的消息流。

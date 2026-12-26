#!/usr/bin/env python3
"""雑誌記事索引のローカルサーバ。静的UI・JSON API・MCPを1プロセスで提供する。

  uv run --with duckdb python server.py [--parquet zassaku.parquet] [--port 8000]

- GET /                       検索UI（index.html）
- GET /api/search?title=図書館 評価&author=&journal=&year_from=2020&year_to=2026&limit=100
                              検索結果をJSONで返す
- POST /mcp                   MCP（JSON-RPC）: tools/list, tools/call
                              ツール: search_articles, index_stats

ParquetはローカルファイルでもURLでもよい。URLの場合はDuckDBが
Rangeリクエストで必要な部分だけ読む。繰り返し使うなら
ローカルに置いたファイルを指定する方が速い。
"""
import argparse
import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).parent
DEFAULT_PARQUET = (
    "https://huggingface.co/datasets/asamiKA/zassaku"
    "/resolve/main/zassaku.parquet"
)
COLUMNS = ["year", "month", "day", "title", "authors", "journal",
           "volume", "number", "issue", "page_range", "article_id",
           "journal_id", "issn", "issn_l"]

PARQUET = DEFAULT_PARQUET


def duckdb_connect():
    import duckdb

    con = duckdb.connect()
    proxy = urllib.parse.urlparse(os.environ.get("https_proxy", ""))
    if proxy.hostname:
        con.execute(f"SET http_proxy='{proxy.hostname}:{proxy.port}'")
        if proxy.username:
            con.execute(f"SET http_proxy_username='{proxy.username}'")
            con.execute(f"SET http_proxy_password='{proxy.password}'")
    con.execute("INSTALL httpfs; LOAD httpfs;")
    return con


def search(title="", author="", journal="", year_from=None, year_to=None,
           limit=100, offset=0):
    """部分一致（スペース区切りAND）で検索し、(総件数, 行リスト) を返す。"""
    where, params = [], []
    for column, value in (("title", title), ("authors", author),
                          ("journal", journal)):
        for word in value.split():
            where.append(f"{column} LIKE ? ESCAPE '\\'")
            params.append("%" + word.replace("\\", "\\\\")
                          .replace("%", "\\%").replace("_", "\\_") + "%")
    if year_from is not None:
        where.append("year >= ?")
        params.append(int(year_from))
    if year_to is not None:
        where.append("year <= ?")
        params.append(int(year_to))
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))

    con = duckdb_connect()
    src = f"read_parquet('{PARQUET}')"
    total = con.execute(
        f"SELECT count(*) FROM {src} {clause}", params).fetchone()[0]
    rows = con.execute(
        f"SELECT {', '.join(COLUMNS)} FROM {src} {clause} "
        "ORDER BY year DESC, month DESC, day DESC LIMIT ? OFFSET ?",
        params + [limit, offset]).fetchall()
    return total, [dict(zip(COLUMNS, r)) for r in rows]


def index_stats():
    con = duckdb_connect()
    src = f"read_parquet('{PARQUET}')"
    total, ymin, ymax, journals = con.execute(
        f"SELECT count(*), min(year), max(year), "
        f"count(DISTINCT journal) FROM {src}").fetchone()
    return {"total": total, "year_min": ymin, "year_max": ymax,
            "journals": journals, "parquet": PARQUET}


TOOLS = [
    {
        "name": "search_articles",
        "description": "雑誌記事索引をタイトル・著者・雑誌名の部分一致"
                       "（スペース区切りAND）と発行年範囲で検索する。"
                       "総件数と新しい順のページを返す。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "author": {"type": "string"},
                "journal": {"type": "string"},
                "year_from": {"type": "integer"},
                "year_to": {"type": "integer"},
                "limit": {"type": "integer", "default": 100},
                "offset": {"type": "integer", "default": 0},
            },
        },
    },
    {
        "name": "index_stats",
        "description": "索引の総件数・収録年範囲・雑誌数を返す。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def mcp_handle(payload):
    method = payload.get("method", "")
    req_id = payload.get("id")
    if method == "initialize":
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "zassaku-search", "version": "0.1"},
        }
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = payload.get("params", {})
        name = params.get("name")
        args = params.get("arguments", {})
        if name == "search_articles":
            total, rows = search(**args)
            out = {"total": total, "rows": rows}
        elif name == "index_stats":
            out = index_stats()
        else:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32602, "message": f"unknown tool {name}"}}
        result = {"content": [{"type": "text",
                                "text": json.dumps(out, ensure_ascii=False)}]}
    elif method.startswith("notifications/"):
        return None
    else:
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, content_type):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = {k: v[0] for k, v in
                 urllib.parse.parse_qs(parsed.query).items()}
        if parsed.path in ("/", "/index.html"):
            html = (BASE / "index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8")
        elif parsed.path == "/api/search":
            try:
                total, rows = search(
                    title=query.get("title", ""),
                    author=query.get("author", ""),
                    journal=query.get("journal", ""),
                    year_from=query.get("year_from") or None,
                    year_to=query.get("year_to") or None,
                    limit=query.get("limit", 100),
                    offset=query.get("offset", 0),
                )
                self._json(200, {"total": total, "rows": rows})
            except Exception as e:
                self._json(500, {"error": str(e)})
        elif parsed.path == "/api/stats":
            try:
                self._json(200, index_stats())
            except Exception as e:
                self._json(500, {"error": str(e)})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/mcp":
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        response = mcp_handle(payload)
        if response is None:
            self._send(202, b"", "application/json")
        else:
            self._json(200, response)

    def log_message(self, fmt, *args):
        pass


def main():
    global PARQUET
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", default=DEFAULT_PARQUET,
                    help="ParquetのパスまたはURL")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--bind", default="127.0.0.1")
    args = ap.parse_args()
    PARQUET = args.parquet
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"http://{args.bind}:{args.port}/  parquet={PARQUET}")
    server.serve_forever()


if __name__ == "__main__":
    main()

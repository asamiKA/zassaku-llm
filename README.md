# LLMと雑誌記事索引を使う

## ブラウザを操作できるエージェントから使う場合

Hugging Face Datasetsで公開したデータセット [`asamiKA/zassaku`](https://huggingface.co/datasets/asamiKA/zassaku)  の全件 Parquet（15,618,570件）を
ブラウザ内から直接検索する静的ページを公開している。

ブラウザ操作が許されたエージェントAIは、このページを開いて検索フォームを操作すればよい。

DuckDB-Wasm を用いて、Hugging Face Datasets へHTTP Range リクエストを行う。

タイトル・著者・雑誌名の日本語部分一致（スペース区切りAND）と発行年の範囲指定を、列指定フォームで組み合わせられる。

## ローカルでMCPサーバとして使う場合

VS Code の Copilot Chat など、MCPクライアントから使いたい場合は、
データセットをダウンロードしてローカルでサーバを立てる。

```bash
# 1. データセットをダウンロード
curl -L -o zassaku.parquet \
  https://huggingface.co/datasets/asamiKA/zassaku/resolve/main/zassaku.parquet

# 2. サーバ起動（検索UI・JSON API・MCPを1プロセスで提供）
uv run --with duckdb python server.py --parquet zassaku.parquet
```

- `GET /` — 検索UI
- `GET /api/search?title=図書館 評価&year_from=2020&limit=100` — JSONで検索結果が返る
  （`title` / `author` / `journal` はスペース区切りANDの部分一致、
  `year_from` / `year_to` / `limit` / `offset` が使える）
- `GET /api/stats` — 総件数・収録年範囲・雑誌数
- `POST /mcp` — MCP（JSON-RPC）。ツールは `search_articles` と `index_stats`

### VS Code から使う場合

ワークスペースに `.vscode/mcp.json` を置く。

```json
{
  "servers": {
    "zassaku-search": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

先に `server.py` を起動しておき、Copilot Chat のエージェントモードで
ツールが有効になっていることを確認する。ローカルLLMを使う場合は、
Copilot の BYOK（Ollama / LM Studio 等）でモデルを切り替えたうえで
同じ MCP サーバが使える。

## プログラムから直接使う場合

DuckDB で Parquet を直接引ける。

```sql
SELECT count(*) FROM read_parquet('zassaku.parquet')
WHERE title LIKE '%図書館%' AND title LIKE '%評価%';
```

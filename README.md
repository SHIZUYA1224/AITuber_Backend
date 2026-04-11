# aituber_backend

## 起動コマンド

依存サービスを起動:

```bash
docker compose -f compose.yml up -d
```

バックエンドを起動:

```bash
poetry run python -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

API ドキュメント:

```text
http://localhost:8000/docs
```

## 初回セットアップ

依存パッケージをインストール:

```bash
poetry install
```

`.env` に最低限これを入れる:

```env
OPENAI_API_KEY=...
GEMINI_API_KEY=...
```

任意:

```env
VOICEVOX_URL=http://localhost:50021
```

`VOICEVOX_URL` を省略した場合は `http://localhost:50021` が使われます。

## 補足

- `OPENAI_API_KEY` はチャットと RAG で使います。
- `GEMINI_API_KEY` は `/voice2text` で使います。未設定だとアプリ起動時の import で失敗します。
- Qdrant は `http://localhost:6333` を参照します。
- 停止するときは `docker compose -f compose.yml down` を使います。

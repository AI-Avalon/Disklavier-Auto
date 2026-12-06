# M1 MacBook Pro ⇔ 自宅 Windows RTX 3070 接続設定ガイド

## 1. 自宅 Windows 側の準備

1. `config.remote.env.example` を `config.remote.env` にコピーし、共通シークレットを設定します。
   ```ini
   DIRECTOR_API_TOKEN="your-long-random-stage-token"
   SYNC_STRATA_URL="http://127.0.0.1:8080/v1"
   OLLAMA_URL="http://127.0.0.1:11434"
   ```
2. `Sync-Strata` または `Ollama` のどちらか一方のみを起動します（両方同時起動時は `remote_director_server.py` が Sync-Strata のみを使用し、8GB VRAM 競合を防止します）。
3. `Win_1_Start_RTX_Director_Host.bat` を起動します。表示された Tailscale IPv4（例：`http://100.64.89.96:8090`）を控えます。
4. Windows Defender Firewall で TCP `8090`（Tailscale インターフェース）を許可します。
5. 大学やホールの Wi-Fi で Tailscale UDP が遮断される環境では `Win_2_Start_Cloudflare_Tunnel.bat` も併せて起動します。

## 2. 本番 M1 MacBook Pro 側の準備

1. `Mac_1_Setup.command` を実行します。
2. 生成された `config.remote.env` を開き、自宅と同じ設定を記入します。
   ```ini
   REMOTE_DIRECTOR_URL="http://100.64.89.96:8090"
   CLOUDFLARE_DIRECTOR_URL="https://xxxx.trycloudflare.com"
   DIRECTOR_API_TOKEN="your-long-random-stage-token"
   DIRECTOR_MODE="AUTO"
   DIRECTOR_TIMEOUT_MS="1500"
   MIDI_PORT_HINT="Disklavier"
   ```
3. `Mac_2_Check_RTX_Tailscale.command` を実行し、以下がすべて `PASS` になることを確認します。
   - `/api/v1/health` RTT とバックエンド/GPU 表示
   - 不正 Bearer トークンの HTTP 401 遮断
   - `/api/v1/direct` 実推論レスポンス
4. ローカル完結のフェイルオーバー試験を走らせる場合は以下を実行します。
   ```bash
   PYTHONPATH=src:. python3 scripts/check_remote_connection.py --self-test
   ```
5. 本番時は USB-C ケーブルで Disklavier と M1 Mac を直結し、`Mac_4_Start_Disklavier_Live.command` を起動します。

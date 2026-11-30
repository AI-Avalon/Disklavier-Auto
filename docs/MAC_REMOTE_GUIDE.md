# 自宅 Windows RTX 3070 × 会場 M1 MacBook Pro ハイブリッド接続ガイド

## 1. 全体接続構成

```mermaid
flowchart LR
    Home["自宅 Windows PC (RAM 64GB / RTX 3070 8GB)\nSync-Strata 125B MoE (Sync-M)\nWin_1_Start_SyncStrata_Host.bat"] -- "Tailscale VPN\nhttp://<TAILSCALE_IP>:8080/v1\nAuthorization: Bearer STRATA_API_KEY" --> Mac["会場 M1 MacBook Pro\nMac_3_Start_Demo.command / Mac_4_Start_Disklavier_Live.command"]
    Mac -- "USB-C / USB-MIDI 1本\n(実機なしでもWeb試聴可)" --> Piano["Yamaha Disklavier\n(または内蔵Web Audioシンセ)"]
```

## 2. 自宅 Windows 側の起動手順

1. VRAM 8GB 競合を防ぐため、Ollama や他の GPU モデルは停止します。
2. `config.remote.env.example` を `config.remote.env` にコピーし、共有する `SYNC_STRATA_API_KEY` を設定します。
3. `Win_1_Start_SyncStrata_Host.bat` を実行します（`STRATA_API_KEY` がある場合 `--host 0.0.0.0 --port 8080 --preset speed` で待ち受け、Tailscale IP を表示します）。

## 3. 会場 M1 Mac 側のセットアップと起動

1. 初回のみ `Mac_1_Setup.command` を実行して仮想環境と依存関係を構築します。
2. `config.remote.env` の `SYNC_STRATA_URL` に自宅 Windows の Tailscale IP（例: `http://100.64.89.96:8080/v1`）と `SYNC_STRATA_API_KEY` を記入します。
3. `Mac_2_Check_Remote_SyncStrata.command` で `/v1/models` 疎通を確認します。
4. **Disklavier 実機なしでMac単体テスト・音響試聴する場合**: `Mac_3_Start_Demo.command` を実行し、ブラウザのデモ再生またはPCキーボード（`A W S E D F T G Y H U J K`）で演奏して、Web Audio シンセの音・大譜表・Sync-Strata 思考メモを確認します。
5. **本番（USB-C 1本で Disklavier 接続）**: `Mac_4_Start_Disklavier_Live.command` を実行し、UI の `Disklavier接続` を押します（`F10` で舞台投影モードへ切替可能）。回線切断時も内蔵 `TheoryDirector` が 1 ms も止めずに引き継ぎ、復旧時に自動復帰します。

# Strata — 単旋律リアルタイム追従・壮大ピアノ共作システム

人間の単旋律ピアノ演奏に対し、15ms未満の低遅延で伴奏・対旋律・連続ペダルを生成し、演奏の強弱・呼吸・モチーフ反復に応じて1曲のクライマックスへ展開するリアルタイム共作システムです。

- 公開比較デモ (GitHub Pages): https://ai-avalon.github.io/Disklavier-Auto/
- 技術構成詳細: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- M1 Mac ⇔ 自宅 RTX 接続ガイド: [docs/MAC_REMOTE_GUIDE.md](docs/MAC_REMOTE_GUIDE.md)

## 本番ハイブリッド構成 (M1 MacBook Pro ⇔ 自宅 Windows RTX 3070)

```mermaid
flowchart LR
    H["演奏者 単旋律 MIDI IN"] -->|"USB-C CoreMIDI"| G["M1 Mac: DisklavierGuard & Fast Loop (<15ms)"]
    G -->|"安全検証済み MIDI OUT + CC#64/67"| P["Yamaha Disklavier"]
    G -->|"非同期要約 (1500ms上限)"| C{"HybridDirectorClient"}
    C -->|"本命: Tailscale (:8090)"| R["自宅 Windows RTX 3070: remote_director_server.py"]
    C -->|"予備: Cloudflare Tunnel (:443)"| R
    R -->|"単一GPU選択"| L["Sync-Strata (:8080) または Ollama (:11434)"]
    C -->|"遅延>1500ms / 断線時 自動退避"| M["M1 Mac LocalTheoryDirector"]
    R -->|"リハーモナイズ JSON"| G
    M -->|"ローカルリハーモナイズ JSON"| G
```

## 5大作曲・安全アルゴリズム

1. **揺れない和声推定 (`src/strata/melody_tracker.py`)**: 時間減衰と拍節・音長重みを掛けたピッチクラス分布で調性（長調・短調・旋法）と機能和声を推定し、最小持続ヒステリシスで経過音によるバタつきを抑制します。打鍵間隔（IOI）からルバート、0.6秒以上の呼吸隙間、4〜8音のモチーフ反復回数を検出します。
2. **Low-Interval Limit と RAM 織体辞書 (`src/strata/voicing_engine.py`)**: `C3` (MIDI 48) 未満の3度・密集和音を排除し、単音・オクターブ・開離5度・10度以上で配置します。起動時に `data/imslp_midi/` 等を `symusic` でインデックス化し、順次経過バス・第一転回形を優先選択します。
3. **呼吸に反応する対旋律 (`src/strata/grand_arc.py`)**: 細かいパッセージ中は中低音の支えに徹し、長音・休符の隙間のみに反行または3度・6度の対旋律（オブリガート）を挿入します。
4. **5段階ダイナミック・アーク (`src/strata/grand_arc.py`)**: Stage 1（ウナ・コルダ `CC#67` 深踏み・開離5度）→ Stage 2（左手開離アルペジオ・和音交代ごとの `CC#64` リペダリング）→ Stage 3（対旋律・掛留音解決）→ Stage 4（ウナ・コルダ解放 `CC#67=0`・重低音オクターブ＋2オクターブ波状展開・拡張和声）→ Stage 5（リタルダンド・トニック着地）へ連続遷移します。
5. **モチーフ反復リハーモナイズ ＆ 物理安全層 (`src/strata/disklavier_guard.py`)**: モチーフ2回目でモーダルインターチェンジ（`bVImaj7`, `bVIIadd9`）・下降バス、3回目以降で保続音上の拡張和声へ再和声化します。同時に人間押下鍵 `±2` 半音の指先ロック、短2度衝突スライド、自己打鍵エコー遮断、30音上限、`[18, 112]` ベロシティ制限、60ms連打禁止、10秒TTL、10ms未満 PANIC を常時実行します。

## MCP 3周チューニング結果 (`docs/demos/mcp_tuning_report.json`)

| シナリオ | Round 1 スコア | Round 3 スコア | 最大追従遅延 | 指先/短2度/低音濁り違反 | 音域拡大率 (S1→S4) | 反復和声変化率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `scenario_1_grand_arch` | 98.56 | 100.00 | 0.26 ms | 0 / 0 / 0 | 3.82x | 1.00 |
| `scenario_2_rubato_breath` | 97.52 | 100.00 | 0.21 ms | 0 / 0 / 0 | 3.74x | 1.00 |
| `scenario_3_modulation_accidentals` | 70.00 (LIL違反 3) | 100.00 | 0.35 ms | 0 / 0 / 0 | 4.06x | 1.00 |
| `scenario_4_motif_reharmonize_4x` | 94.40 | 98.72 | 0.24 ms | 0 / 0 / 0 | 3.42x | 1.00 |

- 比較試聴ファイル: [docs/demos/](docs/demos/) に全4シナリオの Solo / Full MP3・MIDI を出力済みです。

## 画面プレビュー

- 舞台スタジオ UI (PC 1920x1080): [desktop_1920x1080.png](docs/images/desktop_1920x1080.png)
- 舞台投影 F10 モード: [stage_f10_1920x1080.png](docs/images/stage_f10_1920x1080.png)
- モバイル画面 (390x844): [mobile_390x844.png](docs/images/mobile_390x844.png)
- GitHub Pages Demo: [web_demo_1920x1080.png](docs/images/web_demo_1920x1080.png)

## 起動手順

### 自宅側（Windows 11 / RTX 3070）

1. `config.remote.env.example` を `config.remote.env` にコピーし、`DIRECTOR_API_TOKEN` を設定します。
2. `Win_1_Start_RTX_Director_Host.bat` を実行し、`0.0.0.0:8090` のリモート監督サーバと表示された Tailscale IP を確認します。
3. 会場ネットワークが Tailscale UDP を遮断する場合は `Win_2_Start_Cloudflare_Tunnel.bat` を起動し、払い出された HTTPS URL を Mac 側の `CLOUDFLARE_DIRECTOR_URL` に設定します。
4. 単体試聴デモは `Win_3_Start_Demo.bat`、全自動テストと Playwright 監査は `Win_4_Run_SelfCheck.bat` を実行します。

### 本番ステージ側（M1 MacBook Pro / Disklavier USB-C 直結）

1. 初回のみ `Mac_1_Setup.command` を実行して仮想環境と依存ライブラリ（`python-rtmidi` 等）を導入し、`config.remote.env` に自宅 Tailscale URL と同じ `DIRECTOR_API_TOKEN` を記入します。
2. ステージ本番前に `Mac_2_Check_RTX_Tailscale.command` を実行し、RTT・Bearer 認証・推論応答・1500ms フェイルオーバーを検証します。
3. 実機なし試聴は `Mac_3_Start_Demo.command`、Disklavier 実機接続本番は `Mac_4_Start_Disklavier_Live.command` をダブルクリックで起動します。

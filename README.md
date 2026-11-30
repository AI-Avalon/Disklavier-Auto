# Sync-Strata 125B × 単旋律リアルタイム同時並行レイヤリングシステム (`strata-piano`)

> **人間が Yamaha Disklavier（USB-C / USB-MIDI 1本）で弾く単旋律に対し、AIが同時並行で和声・内声・対旋律・両ペダルを重ね、音楽の層をリアルタイムに育て上げるライブ共演・試聴システム。**

旧チェロ連携・マイク入力・UR22・ターンテイキング待機設計をすべて撤去し、`Sync-Strata`（`Qwen3.8-Flash-Next` 125B MoE / `Sync-M`）と `< 15 ms` CPU並列レイヤリングエンジンを核にゼロベースで再構築しました。Disklavier 実機がない環境（M1 Mac や Windows 単体）でも、ブラウザ内蔵 Web Audio ピアノ音源・88鍵盤試奏・実演デモ比較で同じ判断過程と音響効果をリアルタイムに確認できます。

---

## システム全体アーキテクチャ

```mermaid
flowchart LR
    Human["人間ピアニスト\n単旋律入力 (Disklavier / Web鍵盤)"] --> EchoGate["MidiGuard\n自己打鍵エコー100%遮断"]
    EchoGate --> Fast["Fast Loop (CPU独立スレッド < 15ms)\n4声部レイヤー配置 & ルバート追従"]
    Fast -. "非同期・最新1件上書き" .-> Deep["Deep Loop (Sync-Strata 125B MoE / Sync-M)\n動的リハーモナイズ & 40〜65文字思考メモ"]
    Deep -. "O(1) 原子スナップショット\n未到達時はTheoryDirector即座代替" .-> Fast
    Fast --> CollGuard["指先衝突回避 (±2半音迂回)\n短2度衝突自動スライド"]
    CollGuard --> L5["L5 物理安全ゲート\n合算30音上限 / Vel 18-112 / 60ms再打鍵禁止\n両ペダル CC#64・CC#67 40ms間引き / <10ms PANIC"]
    L5 --> Out["Disklavier USB-MIDI 出力\n＆ Web Audio / MP3 モニター音源"]
```

### 自宅 Windows RTX 3070 × 会場 M1 Mac ハイブリッド構成

```mermaid
flowchart LR
    Home["自宅 Windows PC (RAM 64GB / RTX 3070 8GB)\nSync-Strata 125B MoE (Sync-M)\nWin_1_Start_SyncStrata_Host.bat"] -- "Tailscale VPN\nhttp://<TAILSCALE_IP>:8080/v1\nAuthorization: Bearer STRATA_API_KEY" --> Mac["会場 M1 MacBook Pro\nMac_3_Start_Demo.command / Mac_4_Start_Disklavier_Live.command"]
    Mac -- "USB-C / USB-MIDI 1本\n(実機なしでもWeb試聴可)" --> Piano["Yamaha Disklavier\n(または内蔵Web Audioシンセ)"]
```

---

## 画面構成と実機検証スクリーンショット

### 1. ライブ舞台スタジオ（`1920×1080`）＆ 舞台投影モード（`F10`）

- **単色フラットグレー（`#1C1C1E`）＆ 枠線・影・グラデーション全廃**、DOM順固定の極薄幾何学背景、全可視テキスト `13px` 以上を徹底。
- **上段**：`VexFlow 4.2.5 Bravura` 正規大譜表（人間単旋律＝オフホワイト、AI重音＝スレート、現在発音中＝朱色）＋独立和声レーン＋両ペダル連続ゲージ（左 `Una Corda CC#67` / 右 `Damper CC#64`）。
- **中段**：常時表示の `Sync-Strata 125B` 音楽的判断メモ（40〜65文字事実ベース、`MusicalLogicValidator` 検閲済み）・4声部密度・リアルタイム性能計測（`Fast Loop ms` / `Sync-Strata 推論 ms` / `tok/s` / `MIDI ジッター` / 衝突＆エコー遮断カウンタ）＋ 88鍵盤衝突モニター。
- **下段**：`[単旋律のみ (Solo)]` ⇄ `[AI同時重音 (Layer ON)]` ワンクリック聴き比べ、演目デモ再生、重音厚み・呼吸感度スライダー、`Sync-Strata` 接続テスト、USB-MIDI 接続、`F10` 舞台投影切替、`< 10 ms` 緊急 `PANIC`。

![Desktop 1920x1080](docs/images/desktop_1920x1080.png)

| 正規大譜表クローズアップ（VexFlow 4.2.5） | 舞台投影モード（`F10`） |
| --- | --- |
| ![Grand Staff Closeup](docs/images/grand_staff_closeup.png) | ![Stage F10](docs/images/stage_f10_1920x1080.png) |

| モバイル専用 UI（`390×844`・横スクロール `0px`） | GitHub Pages 静的実演比較デモ（`web-demo/`） |
| --- | --- |
| ![Mobile 390x844](docs/images/mobile_390x844.png) | ![Web Demo 1920x1080](docs/images/web_demo_1920x1080.png) |

---

## 実測パフォーマンス・検証結果

| 検証項目 | 結果 | 実測値・根拠 |
| --- | --- | --- |
| `Sync-Strata` 125B MoE (`qwen3.8-flash-next-sync-m`) | **PASS** | `4.0–8.7 s` / 推論、`64.1–87.6 tok/s`（`tail_skip=4`, `enable_thinking=False`） |
| Fast Loop 同時重音レイテンシ（目標 `< 15 ms`） | **PASS** | 10回反復試験最大 **`0.581 ms`**、実演ブラウザ試験 `0.08–0.53 ms` |
| 指先衝突回避（`±2` 半音）＆ 自己打鍵エコー遮断 | **PASS** | 衝突 `0` 件、自己打鍵エコー遮断 `100%` |
| 実機安全上限（30音・Vel `18..112`・`60ms`再打鍵・両ペダル・PANIC） | **PASS** | 合算 `<= 30` 音、`< 10 ms` 緊急停止（実測 `0.005 ms`） |
| 自動テスト (`pytest -v tests/test_parallel_strata.py`) | **PASS** | 10 / 10 PASS（8.01s） |
| Playwright 視覚・5大規約・被りゼロ監査 (`1920`/`1366`/`390`/`F10`) | **PASS** | デザイン違反 `0`、テキスト/SVG被り `0`、モバイル横スクロール `0px`、コンソール/404エラー `0` |
| `/browser` 実ブラウザ対話検証 (`:8000` & `:8001`) | **PASS** | 接続テスト・デモ再生・Solo/Layer切替・88鍵クリック・`F10`・`PANIC`・MP3試聴 全項目 PASS |

---

## クイックスタート

### 1. 自宅 Windows（RTX 3070 8GB / RAM 64GB）

VRAM 8GB 競合を防ぐため、Ollama 等を停止した状態で起動します。

1. `Win_1_Start_SyncStrata_Host.bat` を実行（`config.remote.env` に `SYNC_STRATA_API_KEY` がある場合は Tailscale/LAN 向けに `0.0.0.0:8080` で待受）。
2. `Win_2_Start_Demo.bat` を実行して `http://127.0.0.1:8000` を開く。
3. 自動検証一式を回す場合は `Win_3_Run_SelfCheck.bat` を実行。

### 2. 会場 M1 Mac（Disklavier なし単体テスト ＆ 本番 USB-C 1本接続）

1. 初回のみ `Mac_1_Setup.command` を実行し、`config.remote.env` に自宅 Windows の Tailscale IP（例: `http://100.64.89.96:8080/v1`）を記入。
2. `Mac_2_Check_Remote_SyncStrata.command` で自宅 `Sync-Strata` 疎通を確認。
3. **実機なし試聴・リハーサル**: `Mac_3_Start_Demo.command` を実行（ブラウザのデモ再生やPCキーボード `A W S E D F T G Y H U J K` で内蔵ピアノ音源と `Sync-Strata` 思考メモを即確認可能）。
4. **本番（USB-C / USB-MIDI 1本接続）**: `Mac_4_Start_Disklavier_Live.command` を実行し、UI の `Disklavier接続` を押下。

詳細設計とリモート接続手順は [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) および [docs/MAC_REMOTE_GUIDE.md](docs/MAC_REMOTE_GUIDE.md) を参照してください。

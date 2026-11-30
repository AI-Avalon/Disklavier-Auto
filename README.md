# DISKLAVIER STUDIO / Disklavier-Auto

**単旋律へのリアルタイム同時並行ポリフォニー共鳴システム（Piano-Only Simultaneous Layering × Concurrent LLM Musical Director）**

DISKLAVIER STUDIO は、人間が YAMAHA Disklavier 自動演奏グランドピアノで弾く **1本の単旋律（モノフォニック・メロディ）** に対し、AIが演奏の終了を待たず **同時並行でリアルタイムに音を重ね、音楽の層を育てていく** 舞台対応 AI ピアノ共鳴システムです（チェロ連携・音声入力・1.5秒待機の旧ターンテイキングは完全に撤去し、`archive/legacy_cello/` へ隔離済み）。

接続は **Disklavier USB-MIDI 1本** のみ。人間が弾いた瞬間に **Fast Loop（`< 15ms` 高優先度CPUスレッド）** が ①低音バス（`Bass Anchor`）、②息づく開離内声アルペジオ（`Inner Arpeggio & Harmony`）、③反行対旋律オブリガート（`Counterpoint Obligato`）、④高域倍音共鳴（`Upper Resonance`）、および両ペダル（左 = `UNA CORDA CC#67` / 右 = `DAMPER CC#64`）を同時並走させながら、非同期の **Deep Loop（自宅 RTX 3070 `qwen3.5:4b` 優先・会場 M1 Mac ローカル自動退避）** が同じモチーフの再登場を検知して借用和音・対旋律へと再解釈（Reharmonization & Arc Evolution）し続けます。

- **公開 WebAudio ショーケース (GitHub Pages)**: [https://ai-avalon.github.io/Disklavier-Auto/](https://ai-avalon.github.io/Disklavier-Auto/)
- **GitHub Wiki トップページ**: [AI-Avalon/Disklavier-Auto Wiki Home](https://github.com/AI-Avalon/Disklavier-Auto/wiki)（リポジトリ内ミラー: [docs/wiki/Home.md](docs/wiki/Home.md)）
- **題材起点UIデザイン・書体設計書**: [docs/DESIGN_DIRECTION.md](docs/DESIGN_DIRECTION.md)
- **実測性能・負荷・耐障害レポート**: [docs/PERFORMANCE_AND_READINESS_REPORT.md](docs/PERFORMANCE_AND_READINESS_REPORT.md)

---

## 1. 検証済みステータス & 核心スペック

| 検証項目 | 実装・実測結果 | 対象スイート |
| --- | --- | --- |
| **全自動ユニット ＆ 結合テスト** | **`43 passed`**（`tests/test_parallel_layering.py` 4件含む全9ファイル通過） | `pytest -v tests/` |
| **Fast Loop 同時重音応答 & 非同期分離** | Deep Loop `800ms` 負荷下でも Fast Loop `< 20ms`（実測 `< 5ms`）で即応・無停止 | `test_parallel_layering.py` |
| **指先物理衝突ガード & 自己打鍵除去** | 押下鍵 `±2` 半音ロック（衝突 `0` 件）・臨時記号短2度ゼロ回避・自己打鍵 `100%` 遮断 | `test_parallel_layering.py` |
| **3回反復 LLM 再解釈進化** | 同一旋律の 1回目(五度+バス) → 2回目(借用和音再解釈) → 3回目(対旋律高揚) → 停止時穏当着地 | `test_parallel_layering.py` |
| **L5 物理安全ガード** | 同時発音上限 `<= 30` 音・ベロシティ `18..112`・`PANIC` `< 10ms` 全消音 | `test_safety_guard.py` / `test_stage_system.py` |
| **10回反復 LLM 音楽性評価 (`qwen3.5:4b`)** | 10/10 反復 違反 `0` 件・音楽性批評 `91.7–97.4` 点（全4幕MP3生成含む） | `run_10x_iterative_refinement.py` |
| **ローカル CI 環境模擬 (Ubuntu Runner)** | `39` CIテスト PASS ＋ カタログ 100 曲 (`97.75` 点平均) & 10 MP3 検証 PASS | `scripts/simulate_ci_local.py` |
| **UI ＆ モバイル監査 (Playwright)** | 全29画面状態 (`1920`, `1366`, `390`, `320px`) PASS・エラー `0`・`CLS = 0`・横溢 `0px` | `scripts/playwright_audit.py` |

---

## 2. 「2層同時並走エンジン（Fast Reflex × Deep LLM Director）」

```mermaid
flowchart LR
  subgraph VENUE["会場 (Disklavier USB-MIDI 1本)"]
    HUMAN["人間の単旋律打鍵 (MIDI IN / 画面鍵盤)"]
    DK["YAMAHA Disklavier (Delay In = OFF)"]
    FAST["Fast Loop エンジン (<15ms CPUスレッド)<br/>RubatoPulseEstimator / 4層同時重音 / 停止時1-2拍着地"]
    GUARD["KeyCollisionGuard (±2半音保護 / 短2度ゼロ回避)<br/>+ EchoSuppressionLedger (自己打鍵100%除去)"]
    L5["L5 安全出力 (30音上限 / VDL先読み / 5ms PANIC)"]
    UI["Studio & Stage HUD (/studio · /stage · Solo比較)"]
    HUMAN -->|"USB-MIDI IN"| GUARD
    GUARD -->|"純粋単旋律のみ通過"| FAST
    FAST --> GUARD
    FAST -->|"VDL先読み MIDI OUT + CC#64/67"| L5
    L5 --> DK
    FAST --> UI
  end

  subgraph DEEP["Deep Loop 非同期 LLM 音楽監督 (自宅RTX 3070 優先 / Mac退避)"]
    TE["TokenEconomizer + MotifRepetitionTracker"]
    RTX["自宅 RTX 3070 remote_gpu_server.py (/api/v1/infer/harmonic_field)<br/>Ollama qwen3.5:4b (VRAM 8GB常駐)"]
    MAC["会場 M1 Mac ローカルOllama / 和声理論フォールバック"]
    TE -->|"Tailscale / Cloudflare Tunnel"| RTX
    RTX -.->|"遅延・断線時は演奏を止めず自動退避"| MAC
  end

  FAST -->|"非同期ピッチ列履歴"| TE
  RTX -->|"HarmonicField ロックフリー更新"| FAST
  MAC -->|"HarmonicField ロックフリー更新"| FAST
```

### 2.1 同一単旋律 3回反復リハーモナイズ ＆ 衝突ゼロパイプライン

```mermaid
flowchart TB
  In["人間単旋律 (D4-F4-A4-G4)"] --> Echo["EchoSuppressionLedger<br/>(自己打鍵100%除去)"]
  Echo --> Track["MotifRepetitionTracker + Deep Loop"]
  Track -->|"1回目"| S1["Stage 1: 透明な五度 + 低音バス支え"]
  Track -->|"2回目"| S2["Stage 2: 借用和音再解釈 (Bbmaj7#11) + 開離内声"]
  Track -->|"3回目"| S3["Stage 3: 半音階内声 + 反行対旋律オブリガート"]
  Track -->|"停止 / 弱奏"| S4["Stage 4: ウナ・コルダ踏み込み + 1-2拍穏当着地"]
  S1 & S2 & S3 & S4 --> Guard["KeyCollisionGuard (±2半音保護 / 短2度ゼロ回避)"]
  Guard --> Out["Disklavier USB-MIDI OUT (<= 30音 L5安全上限)"]
```

### 2.2 RTX 3070 (VRAM 8GB) 動的調停遷移

```mermaid
stateDiagram-v2
  [*] --> ParallelDirector: 同時並走モード (Deep Loop Ollama qwen3.5:4b 常駐)
  ParallelDirector --> NotaGenLive: Mode [3] NotaGen ライブ開始
  NotaGenLive --> EvictOllama: keep_alive=0 GPU退避
  EvictOllama --> NotaGenFP16: 8GB VRAMを NotaGen-Small へ専有割当
  NotaGenFP16 --> ParallelDirector: 生成完了後 同時並走監督へ復帰
```

### 2.3 NotaGen 小節逐次生成 ＆ CI / GitHub Pages 検証フロー

```mermaid
sequenceDiagram
  participant User as 奏者 / UI (Mode 3)
  participant Plan as PeriodStructurePlanner
  participant Gen as NotaGenSmall / LLM
  participant Guard as LivePolyphonyGuard
  User->>Plan: コンセプト + 調性 + 4..16小節指定
  Plan->>Gen: 前楽節(半終止) -> 後楽節(完全終止) 構造設計
  loop 1小節ずつリアルタイム生成
    Gen->>Guard: [V:1] 主旋律 / [V:2] バス対位線
    Guard-->>User: 大譜表描画 + WebAudio / Disklavier 発音
  end
```

---

## 3. 4つのスタジオ・ワークスペース（全画面 Solo 比較対応）

1. **`[1] 単旋律・同時並走`（`#view-parallel` / `/studio`）**:
   - 人間の単旋律に対して 4層オーケストレーション（低音バス支え / 内声開離アルペジオ / 反行対旋律オブリガート / 高域倍音共鳴）と両ペダル（左 `UNA CORDA CC#67` / 右 `DAMPER CC#64`）を同時並行で重ねます。
   - **`Solo比較` 1クリック切替（`#btn-solo-toggle`）**: 人間の単旋律のみ vs AI同時重音ON を演奏中・試聴中に即座に聴き比べ可能です。
   - **同一単旋律 3回反復テストボタン**: 同じ旋律（`D4–F4–A4–G4`）を1回目・2回目・3回目として鳴らし、Deep Loop がリハーモナイズと層厚を進化させる様子を即座に確認できます。
2. **`[2] 鍵盤衝突ガード・再解釈`（`#view-piano`）**:
   - 画面鍵盤クリック・PCキーボード（`A W S E D F T G Y H U J K`）・実機 Disklavier 打鍵に合わせて、人間が押さえている鍵盤の **前後 `±2` 半音（Human Occupied Zone）** をリアルタイムに視覚ロックし、AI が絶対に指と衝突せず短2度も避けて協和音を重ねる挙動を確認できます。
3. **`[3] NotaGen / LLM 自動展開`**:
   - 日本語指示・調性・動機シード・小節数（4〜16小節）を指定し、前楽節（半終止）→後楽節（完全終止）を1小節ずつリアルタイム生成・両手大譜表描画します。
4. **`[4] デモ試聴・Solo比較アーカイブ`**:
   - 品質監査済み 100 作品（高音質 MP3 10 曲含む）を 4層別 `SOLO` / `MUTE`、ハーモニック X-Ray、タイムマシン大譜表で解析し、AI重音ON/OFF 聴き比べが行えます。

---

## 4. 起動手順（自宅 RTX 3070 ＋ 会場 M1 Mac）

### 4.1 自宅 Windows 11 PC (RTX 3070 8GB) — 常駐推論ホスト

```bat
cd /d d:\Users\gakuto\Documents\GitHub\Disklavier-Auto
set DISKLAVIER_API_TOKEN=YourStrongTokenHere
start_remote_gpu_host.bat
```

- 大学Wi-Fi等で Tailscale VPN 通信が制限される場合の予備トンネル起動: `start_external_tunnel.bat`

### 4.2 会場 M1 MacBook Pro — Finder `.command` ランチャー / CLI

1. **初回セットアップ & 接続設定**:
   ```bash
   ./setup_mac.sh
   cp config.remote.env.example config.remote.env
   chmod 600 config.remote.env
   ```
   `config.remote.env` に `DISKLAVIER_REMOTE_URL` と `DISKLAVIER_API_TOKEN` を設定します（Git 管理外）。
2. **実機機材結線（Disklavier USB-MIDI 1本のみ）**:
   - **YAMAHA Disklavier 本体メニュー**: **`Delay In = OFF`** に設定。
   - **USB-MIDI**: M1 Mac ⇔ Disklavier を直結（UR22 / チェロマイクは不要）。
3. **Finder ダブルクリック起動（`.command` ランチャー）**:
   - **`Mac_1_Check_RTX.command`**: Tailscale 疎通・`check_remote_connection.py`・Mac 上の CoreMIDI / CoreAudio 出力デバイスを一括確認。
   - **`Mac_2_Start_Demo_with_RTX.command`**: 実機なしで自宅 RTX と繋ぎ、Mac スピーカー試聴 ＋ Studio UI（`/studio?demo=1`）を起動。
   - **`Mac_3_Start_Stage_Production.command`**: 舞台本番用（`--mode AUTO --production` で実機 Disklavier USB-MIDI 直結 ＋ 黒箱録画 ON ＋ 自動フェイルオーバー）。

---

## 5. UI アートディレクション ＆ スクリーンショット（Playwright 29状態監査済）

正規 VexFlow 4.2.5 (Bravura) 大譜表彫刻エンジンと、舞台照明に溶け込むフラット・ダーク・エディトリアル設計（`#1C1D20` / `F10` 時 `#141517`、書体 `Shippori Mincho` + `Cormorant Garamond` + `Noto Sans JP` + `JetBrains Mono`、最小可視フォント `>= 13.0px`、スマホ `390px`/`320px` 横溢 `0px`）を採用しています。

| 正規 VexFlow 大譜表クローズアップ | Studio Mode [1] 単旋律・同時並走 (1920×1080) |
| :---: | :---: |
| ![VexFlow Grand Staff Closeup](docs/images/audit_grand_staff_closeup.png) | ![Mode 1 Parallel Layering](docs/images/studio_mode1_cello.png) |

| Studio Mode [2] 鍵盤衝突ガード (`±2` 半音) | Stage HUD (`/stage`) | GitHub Pages 公開デモ (1920×1080) |
| :---: | :---: | :---: |
| ![Mode 2 Key Collision Guard](docs/images/studio_mode2_piano.png) | ![Stage HUD](docs/images/stage_hud_mode_b_cello.png) | ![Web Demo](docs/images/web_demo_1920x1080.png) |

| スマホ Mode [1] 同時並走 (390×844) | スマホ 論理思考トレース (390×844) | スマホ Mode [4] Solo比較アーカイブ (390×844) |
| :---: | :---: | :---: |
| ![Mobile Mode 1](docs/images/mobile_mode1_cello.png) | ![Mobile Logic Trace](docs/images/mobile_logic_trace_390x844.png) | ![Mobile Mode 4](docs/images/mobile_mode4_library.png) |

---

## 6. テスト・検証コマンド

```bat
:: 1. 完全自己点検 (43 pytest + システム整合性 + 100曲MP3 + CI模擬 + Playwright + Ollama 10回反復)
run_self_check.bat

:: 2. 新規 同時並行レイヤリング単体・結合テストのみ高速実行
.venv\Scripts\python.exe -m pytest -v tests\test_parallel_layering.py

:: 3. GitHub Actions 同等軽量 CI 模擬
.venv\Scripts\python.exe scripts\simulate_ci_local.py
```

---

## 7. GitHub Wiki ドキュメント（ローカルミラー `docs/wiki/`）

- [Wiki Home](docs/wiki/Home.md) — 全体構成・最短起動コマンド
- [01. 2層同時並走エンジン & 会場Mac⇔自宅RTXハイブリッド設計](docs/wiki/01-Architecture-and-Hybrid-RTX-Mac.md)
- [02. 導入・外部公開・起動手順](docs/wiki/02-Installation-Windows-RTX-and-M1-Mac.md)
- [03. 舞台運用・実機・黒箱記録](docs/wiki/03-Live-Stage-Operations-and-Hardware.md)
- [04. 6段階論理トレース＆音楽法則](docs/wiki/04-Logic-Trace-and-Musical-Engine.md)
- [05. UIアートディレクション＆A11y](docs/wiki/05-UI-Design-Direction-and-Accessibility.md)
- [06. 実測性能・負荷試験・トラブル対応](docs/wiki/06-Performance-Benchmarks-and-QA.md)

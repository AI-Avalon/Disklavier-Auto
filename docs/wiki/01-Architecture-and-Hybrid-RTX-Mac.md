# 01. 2層同時並走エンジン & 会場Mac⇔自宅RTXハイブリッド設計

## 1. ゼロベース刷新：「待つAI」から「同時並行で育てるAI」へ

旧設計（チェロ音声入力・UR22 NLMS・1.5秒待機のターンテイキング）を完全に廃止し、**Disklavier USB-MIDI 1本** の同時並行ポリフォニー共鳴に特化しています。

- **Fast Loop (`src/parallel/fast_loop_engine.py`, `< 15ms` 高優先度CPUスレッド)**:
  LLM や通信を一切待たず、人間が弾く単旋律打鍵に対して即座に **Bass Anchor / Inner Arpeggio & Harmony / Counterpoint Obligato / Upper Resonance** と両ペダル (`CC#64` / `CC#67`) を重ねます。
- **Deep Loop (`src/parallel/deep_loop_director.py`, 非同期バックグラウンド)**:
  `TokenEconomizer` の圧縮文脈を自宅 RTX 3070（または会場 Mac ローカル Ollama `qwen3.5:4b`）へ非同期送信し、不変スナップショット `HarmonicField` を更新し続けます。
- **KeyCollisionGuard (`src/parallel/key_collision_guard.py`)**:
  人間が押下中の鍵盤 `±2` 半音（Human Occupied Zone）を物理ロックして指衝突をゼロ化し、臨時記号や急な転調兆しに対する短2度・長7度衝突を協和音へ即時スライド回避します。

```mermaid
flowchart LR
  subgraph VENUE["会場 (演奏ステージ — Disklavier USB-MIDI 1本)"]
    HUMAN["人間の単旋律打鍵 (MIDI IN)"]
    DK["YAMAHA Disklavier (Delay In = OFF)"]
    FAST["Fast Loop エンジン (<15ms 同時重音 · Rubato追従 · ±2半音ガード · 30音L5安全上限)"]
    HUD["Live Studio & Stage HUD (/studio · /stage · Solo 1クリック比較)"]
    HUMAN -->|"USB-MIDI IN (EchoSuppressionLedger 100%自己打鍵分離)"| FAST
    FAST -->|"VDL先読み MIDI OUT + CC#64/67"| DK
    FAST --> HUD
  end

  subgraph DEEP["Deep Loop 非同期LLM音楽監督 (自宅RTX 3070 優先 / Mac退避)"]
    TE["TokenEconomizer + MotifRepetitionTracker (1/2/3回目再解釈判定)"]
    GPU["remote_gpu_server.py (/api/v1/infer/harmonic_field) + qwen3.5:4b"]
    LOC["Mac Local Ollama (qwen3.5:4b) / 決定論和声理論ルール"]
    TE -->|"Tailscale / Cloudflare Tunnel"| GPU
    GPU -.->|"1800ms超・断線時 自動フェイルオーバー"| LOC
  end

  FAST -->|"非同期スナップショット送信"| TE
  GPU -->|"HarmonicField ロックフリー差し替え"| FAST
  LOC -->|"HarmonicField ロックフリー差し替え"| FAST
```

## 2. コンポーネント一覧 (`src/parallel/` + `src/stage/`)

| 層 / モジュール | 主担当クラス | 役割 | 実行場所 |
| --- | --- | --- | --- |
| Fast Loop 同時重音 | `FastLoopLayeringEngine`, `RubatoPulseEstimator` | 打鍵 `<15ms` 同時ハーモナイズ、音間ラン二ング対旋律、ルバート同期、停止時1–2拍穏当終止 | 会場 M1 Mac |
| 物理衝突・自己打鍵防御 | `KeyCollisionGuard`, `EchoSuppressionLedger` | 押下中鍵盤 `±2` 半音保護ゾーン、短2度/長7度スライド回避、AI自打鍵100%除去 | 会場 M1 Mac |
| Deep Loop LLM監督 | `DeepLoopMusicalDirector`, `MotifRepetitionTracker` | 同一単旋律の1回目(五度+バス)→2回目(借用和音再解釈)→3回目(対旋律高揚)の進化舵取り | 自宅 RTX (退避: Mac) |
| 動的場モデル | `HarmonicField`, `build_pitch_gravity_map` | ピッチクラス `0..11` の `O(1)` 協和マップ、4層密度、両ペダル方針、40–65字アナリーゼ保持 | 共有不変モデル |
| L5 Disklavier 出力 | `DisklavierStageOutputLayer` | 30音ポリ上限、ベロシティ `18..112` クランプ、CC間引き、`5ms` 緊急PANIC | 会場 M1 Mac |
| 4候補・NotaGen・HUD | `stage_server.py`, `MultipleCandidateComposer`, `LiveNotaGenStreamer` | 4解釈並行監査、NotaGen-Small/LLM生成、6段階論理思考トレース、Solo比較切替 | 会場 Mac / 自宅 RTX |

## 3. 無停止自動フェイルオーバー状態遷移 (`HybridInferenceClient`)

1. **`AUTO`（本番推奨）**: 自宅 RTX (`remote_rtx`) へ Bearer 認証付き HTTP/HTTPS (`POST /api/v1/infer/harmonic_field` / `deliberate`) を非同期送信します。その間も Fast Loop は直近の `HarmonicField` を参照して `<15ms` で音を重ね続けます。
2. **`> timeout_ms`（既定 `1800 ms`）またはソケット切断を検知した瞬間**: 例外を外へ漏らさず会場 M1 Mac 側のローカル推論（`mac_local_failover`）へ無停止切替します。
3. **サーキットブレーカー & 自動復帰**: `recovery_cooldown_s` 経過後に `/api/v1/health` が復帰すれば自動的に `remote_rtx` 監督へ戻ります。

## 4. RTX 3070 8GB VRAM 動的調停 (`RTX3070VRAMManager`)

```mermaid
stateDiagram-v2
  [*] --> ParallelDirector: 同時並走モード (Deep Loop Ollama qwen3.5:4b 常駐)
  ParallelDirector --> NotaGenLive: [3] NotaGen ライブ生成開始
  NotaGenLive --> UnloadOllama: keep_alive=0 GPU退避
  UnloadOllama --> RunNotaGenFP16: 8GB VRAMをNotaGen-Smallへ解放
  RunNotaGenFP16 --> ParallelDirector: 完了後リアルタイム音楽監督へ復帰
```

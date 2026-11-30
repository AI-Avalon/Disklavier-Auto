# Sync-Strata 125B × 単旋律リアルタイム同時並行レイヤリング — 設計・アーキテクチャ仕様

## 1. システム構成（チェロ・ターンテイキング完全撤去後の新設計）

本システムは **「人間が Yamaha Disklavier（USB-C / USB-MIDI 1本）で弾く単旋律に対し、AIが同時並行で和声・内声・対旋律・両ペダルを重ね、音楽の層をリアルタイムに育て上げる」** ことに特化したゼロベース再構築版です。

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

## 2. 二層リアルタイム並列ループ

| 層 | 実行環境 | 応答遅延 | 担当役割 |
| --- | --- | --- | --- |
| **Fast Loop** (`src/strata_piano/fast_layerer.py`) | CPU独立高優先度スレッド | **< 15 ms**（実測 ~0.1–1.2 ms） | 4声部同時発音（Bass / Inner / Counterpoint / Upper）、IOIテンポ追従、4-3/9-8/7-6掛留解決、短2度衝突スライド、両ペダルリペダリング |
| **Deep Loop** (`src/strata_piano/deep_director.py`) | 自宅RTX 3070 + RAM 64GB (`Sync-Strata` 125B MoE) | 非同期並走（55–75 tok/s） | 反復回数に応じたリハーモナイズ（1回目:透明な5度 → 2回目:代理和音と内声半音 → 3回目:転調と対旋律カノン → 終盤:ウナ・コルダ）、`MusicalLogicValidator` 検閲済み事実メモ |

## 3. 実機物理安全規約 (`src/strata_piano/midi_guard.py`)

1. **指先衝突回避 (`Key Collision Guard`)**: 人間が押下中（および離鍵直後 220 ms）の鍵盤前後 `±2` 半音をロックし、AI声を別オクターブまたは安全和声音へ自動迂回させる。
2. **自己打鍵エコーキャンセラ (`Echo Suppression Ledger`)**: AIが送信した `(pitch, is_note_on)` を 180 ms 還流窓で照合し、MIDI IN へ戻るAI自身の打鍵を100%除外する。
3. **ハードウェア物理上限**: 合算同時発音数 `<= 30`、AIベロシティ `18..112`、同一鍵 `60 ms` 再打鍵禁止、`10.0 s` TTL強制消音、両ペダル（`CC#64` / `CC#67`）`40 ms` / `±3` デッドバンド間引き、`CC#66` 遮断、`< 10 ms` 緊急 PANIC。

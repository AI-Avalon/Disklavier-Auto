# Disklavier-Auto 運用・技術ドキュメント Wiki

YAMAHA Disklavier 自動演奏グランドピアノと人間のピアニストが **USB-MIDI 1本** で向き合い、人間が弾く単旋律に対して AI が同時並行で音と両ペダルを重ねていくリアルタイム共鳴システム **Disklavier-Auto（Piano-Only Simultaneous Polyphony × Concurrent LLM Musical Director）** の公式ドキュメントです。

会場に重いデスクトップPCを持ち込めないライブ環境に対応するため、**「会場 M1 MacBook Pro（Fast Loop `< 15ms` 同時重音・指先`±2`半音衝突ガード・L5 30音安全ガード・HUD）」** と **「自宅 RTX 3070 Windows PC（Deep Loop LLM 音楽監督・借用和音再解釈・NotaGen）」** を非同期に分離結合し、遅延や回線断線時にも演奏を止めない無停止自動フェイルオーバーを備えています。

## Wiki 目次

1. [01. 2層同時並走エンジン & 会場Mac⇔自宅RTXハイブリッド設計](01-Architecture-and-Hybrid-RTX-Mac)
2. [02. 導入・外部公開・起動手順 (Windows RTX ＆ M1 Mac)](02-Installation-Windows-RTX-and-M1-Mac)
3. [03. 舞台運用・実機Disklavier USB-MIDI設定・黒箱全記録](03-Live-Stage-Operations-and-Hardware)
4. [04. 6段階「論理思考トレース」・音楽エンジン仕様](04-Logic-Trace-and-Musical-Engine)
5. [05. UIアートディレクション・書体選定・アクセシビリティ規約](05-UI-Design-Direction-and-Accessibility)
6. [06. 実測性能ベンチマーク・負荷試験・トラブルシューティング](06-Performance-Benchmarks-and-QA)

## 前夜（自宅RTX PC）＆ 当日会場（M1 Mac）クイックリファレンス

### 自宅 RTX 3070 Windows 11 PC（常駐待機）

```bat
set DISKLAVIER_API_TOKEN=<共有する強力な任意のトークン>
start_remote_gpu_host.bat
```

- 大学Wi-Fi等で Tailscale VPN 通信が制限される場合の予備トンネル起動:

```bat
start_external_tunnel.bat
```

### 会場 M1 MacBook Pro（Finder ダブルクリックまたは CLI）

- **`Mac_1_Check_RTX.command`**: 事前接続・Disklavier USB-MIDI / CoreAudio出力テスト
- **`Mac_2_Start_Demo_with_RTX.command`**: デモ起動（`/studio?demo=1` + Macスピーカー試聴）
- **`Mac_3_Start_Stage_Production.command`**: 本番ステージ起動（`/stage` + USB-MIDI直結）

## リンク

- リポジトリルート: [AI-Avalon/Disklavier-Auto](https://github.com/AI-Avalon/Disklavier-Auto)
- 公開 WebAudio デモ: [GitHub Pages Studio Demo](https://ai-avalon.github.io/Disklavier-Auto/)
- デザイン設計書: [docs/DESIGN_DIRECTION.md](https://github.com/AI-Avalon/Disklavier-Auto/blob/main/docs/DESIGN_DIRECTION.md)
- 実測性能レポート: [docs/PERFORMANCE_AND_READINESS_REPORT.md](https://github.com/AI-Avalon/Disklavier-Auto/blob/main/docs/PERFORMANCE_AND_READINESS_REPORT.md)

<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 操作マニュアル

Crustel は、撮りためたスクリーンショットや写真を整理できる Windows アプリです。お気に入りの1枚から似た画像を探したり、イベントや衣装で絞り込んだりできます。

**[Windows 版をダウンロード](https://github.com/TakayunDev/Crustel/releases)**

*画面例の画像と解析結果は説明用のサンプルです。画像をクリックすると拡大できます。*

[![Crustelの画像ビューアーと類似ピックアップ](viewer-ja.png)](viewer-ja.png)

※ 画面内の画像と検索スコアは説明用のサンプルです。

## まずは1枚から

1. リリースの **Assets** からインストーラーを入手し、初回起動時に CPU か NVIDIA GPU を選びます。
2. チュートリアルで画像フォルダを追加し、**保存** を押します。
3. 2ページ目の **お試し解析** で最大4枚を試せます。最後のページで、今後使う分類を選びます。

画像はこのPC内で解析します。Crustel が解析対象の画像をインターネットや外部サーバーへアップロードすることはありません。初回のライブラリやモデルのダウンロードにはインターネット接続が必要です。

## 目的別ガイド

- [インストールと初期設定](start.md)
- [画像ビューアーとショートカット](viewer.md)
- [タグ・日付・自然言語で検索](search.md)
- [類似ピックアップ](similar.md)
- [画像解析とカテゴリ](analysis.md)
- [顔の分類・名前・統合](faces.md)
- [モデル・翻訳・読み込み速度](settings.md)
- [キャッシュとPC移行](cache.md)
- [困ったとき](troubleshooting.md)
- [開発ガイド](development.md)
- [第三者ライセンス](licenses.md)

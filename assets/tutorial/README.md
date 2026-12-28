<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# チュートリアルの参考画像

登録フォルダから画像を読み込めるときは、ランダムに選んだ最大4枚で操作図を生成します。読み込み中や画像がない場合に使う参考画像は、このフォルダに下記の名前で置いてください。配布版では `Crustel.exe` と同じ場所にある `_internal/assets/tutorial/` を使用します。

| 手順 | ファイル名 |
| --- | --- |
| 作例の解析 | `samples.png` |
| 画像解析 | `analysis.png` |
| 類似画像検索 | `similar.png` |
| タグ検索 | `tags.png` |
| カレンダー | `dates.png` |
| 顔分類 | `faces.png` |
| 顔枠クリック検索 | `face_click.png` |
| 自然言語検索 | `semantic.png` |
| キャッシュ管理 | `cache.png` |
| メタデータ | `metadata.png` |
| VRChatのワールドページ | `world.png` |

PNG、JPG、JPEG、WebP に対応しています。日本語専用の画像は `ja/samples.png` のように配置します。言語別の画像、共通画像の順に探し、どちらも読み込めない場合は組み込みの操作図を表示します。画像の縦横比は維持されます。

<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 第三者ライセンス

## デスクトップアプリ

Crustel 独自のコードには [Apache License 2.0](https://github.com/TakayunDev/Crustel/blob/main/LICENSE) を適用しています。ライブラリの利用条件はアプリの **ヘルプ → ライセンス一覧** から確認できます。配布版の一覧は `_internal/licenses.json` にあります。

- **Qt・PySide6・Shiboken6** は [LGPLv3](https://www.gnu.org/licenses/lgpl-3.0.html) で利用します。差し替え手順は `licenses/Qt-LGPL.txt`、対応する上流ソースは配布版の `licenses/sources/` にあります。[ビルド手順](development.md)
- **PyTorch・TorchVision** は選択した環境に応じて取得します。配布元のパッケージに含まれるライセンスと表示を保持してください。GPU用ライブラリには別途 [NVIDIA の条件](https://docs.nvidia.com/cuda/eula/) が適用されます。
- **tqdm** は MIT と MPL 2.0 のコードを含みます。アプリの一覧でバージョンを確認し、[配布元の履歴](https://pypi.org/project/tqdm/#history)から対応するソースを取得できます。

## ダウンロードするAIモデル

モデルの重みは利用時に配布元から取得します。以下は標準の選択肢です。独自に追加したモデルも含め、再配布する前に対象のリビジョンの条件を確認してください。

| 用途 | 配布元とモデルカード | 公表ライセンス |
| --- | --- | --- |
| タグ・顔の特徴抽出 | [SmilingWolf/wd-vit-tagger-v3](https://huggingface.co/SmilingWolf/wd-vit-tagger-v3) | Apache-2.0 |
| タグ・顔の特徴抽出 | [SmilingWolf/wd-swinv2-tagger-v3](https://huggingface.co/SmilingWolf/wd-swinv2-tagger-v3) | Apache-2.0 |
| タグ・顔の特徴抽出 | [SmilingWolf/wd-convnext-tagger-v3](https://huggingface.co/SmilingWolf/wd-convnext-tagger-v3) | Apache-2.0 |
| 顔検出（S / N） | [deepghs/anime_face_detection](https://huggingface.co/deepghs/anime_face_detection) | MIT |
| 自然言語検索 | [google/siglip2-base-patch16-224](https://huggingface.co/google/siglip2-base-patch16-224) | Apache-2.0 |
| 自然言語検索 | [google/siglip2-base-patch16-384](https://huggingface.co/google/siglip2-base-patch16-384) | Apache-2.0 |
| 翻訳 | [Mitsua/elan-mt-tiny-en-ja](https://huggingface.co/Mitsua/elan-mt-tiny-en-ja) | CC BY-SA 4.0 |
| 翻訳 | [Qwen/Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) | Apache-2.0 |

CPU軽量版（INT8）は WD ViT v3 と同じ重みを利用します。[Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) の再配布時はライセンスを添付し、該当する表示を保持して変更したファイルを明示してください。MIT の配布物には著作権表示と許諾文を残してください。

**ElanMT Tiny** の作者は ELAN MITSUA Project / Abstract Engine です。[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/deed.ja) は商用利用を認めています。モデルを共有するときは作者・ライセンスへのリンク・変更の有無を明示してください。改変版を共有するときは同じライセンスまたは互換ライセンスが必要です。この条件がアプリ本体や個々の翻訳結果すべてに自動的に及ぶわけではありません。

## マニュアル

サイトには [Material for MkDocs](https://github.com/squidfunk/mkdocs-material) を使用しています。[著作権表示と MIT ライセンス全文](material-license.txt)

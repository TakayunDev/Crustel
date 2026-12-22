<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crustel

[日本語](README.md) | [English](README.en.md)

Crustel は、画像の閲覧、類似画像の検索、画像の自動分類を行う Windows 向けアプリです。

**[Windows x64 版をダウンロード（GitHub Releases）](https://github.com/TakayunDev/Crustel/releases)**

Assets の `Crustel-v…-windows-x64-cpu.zip` をダウンロードし、ZIP 全体を展開して `Crustel/Crustel.exe` を起動してください。`_internal` フォルダーは exe と同じ場所に置いてください。Python のインストールは不要です。

初回起動時は別ウィンドウにチュートリアルが表示されます。ゲームのスクリーンショット保存先を設定し、画像を解析してから、類似画像検索、タグ検索、メタデータの表示、VRChatのワールドページの開き方を順に試せます。「ヘルプ → チュートリアル」または F1 でいつでも開けます。[参考画像の差し替え方法](assets/tutorial/README.md)

## 機能

- フォルダー内の画像をタイル表示または単体表示
- 画像を基準にした類似画像検索
- 画像の自動分類と、結果のツリー表示
- 日本語・英語・中国語（簡体字・繁体字）・韓国語・ドイツ語・フランス語表示に対応
- Windows のライト・ダークテーマに対応

カテゴリ分けでは、設定で選んだWDタグ付けモデルで画像のタグと確率を推定し、内蔵ルールで分類します。1階層目は「キャラクター」か「風景・その他」、2階層目はクリスマスやハロウィンなどのイベントを優先し、該当しなければ和服・メイド・水着・制服などの衣装で分けます。類似ピックアップはタグ特徴量と、初回検索時に計算してキャッシュする見た目の特徴量を使って候補を並べます。

## 動作環境

- 64-bit Windows
- exe版はPythonと推論用ライブラリを同梱しています。モデルとタグ一覧は初回利用時に、設定したキャッシュフォルダ内の `models` にダウンロードします。
- ソースから起動する場合は、64-bit Python 3.11 以降と PySide6 Essentials が必要です。

## インストールと起動

### uv でセットアップする場合（Windows x64、CPU 版）

[uv](https://docs.astral.sh/uv/) をインストールし、プロジェクトのルートで実行します。Python 3.15 とビルド用の依存関係もセットアップされます。`make setup` でも同じ同期を実行できます。

```powershell
uv sync --locked
uv run --locked python crustel_launcher_gui.py
```

### NVIDIA GPU 版（CUDA 13.2）

配布版は `CrustelSetup-<バージョン>-gpu.exe` と同じバージョンの `-gpu-*.bin` をすべて同じフォルダーに保存し、EXE を実行してください。CUDA 13.2 対応の NVIDIA ドライバーが必要です。

開発用の GPU 環境は CPU 版とは別の `.venv-gpu` に作成します。

```powershell
make setup-gpu
.\.venv-gpu\Scripts\python.exe crustel_launcher_gui.py
```

`make build-gpu` で `dist-gpu/Crustel` にアプリを生成できます。`make installer-gpu` はアプリのビルドから分割インストーラーの生成まで実行します。

### pip でセットアップする場合

プロジェクトのフォルダーでコマンドを実行してください。パッケージのインストールと起動には、同じPython環境を使います。

```powershell
python -m pip install --upgrade "PySide6-Essentials>=6.8,<7" Pillow numpy pandas timm torchvision huggingface_hub tqdm
# PyTorch公式ページでWindowsとCPUまたはCUDAを選び、表示されたコマンドを実行
python crustel_launcher_gui.py
```

ソースから起動する場合は、類似検索・カテゴリ分けにPyTorchが必要です。[PyTorch公式のインストーラー選択ページ](https://pytorch.org/get-started/locally/)でWindowsとCPUまたはCUDA環境を選んでください。

プロジェクトのフォルダー構成を保ったまま、ルートフォルダーから起動してください。初回起動後、設定で画像フォルダーと特徴量DBの保存先を指定します。

ソース版の個人設定は `config/crustel_launcher_settings.json` に保存され、Git の管理対象外です。旧版の設定がルートに残っている場合は、新しい設定ファイルがなければ旧版を読み込み、次回の保存時に新しい場所へ書き込みます。

## exeのビルド

ビルド用パッケージをインストールし、同じPython環境にPyTorchを追加してから、プロジェクトのルートフォルダーで`make`を実行してください。PyTorchは[公式のインストーラー選択ページ](https://pytorch.org/get-started/locally/)でWindowsとCPUまたはCUDAを選び、表示されたコマンドを使います。ビルドした配布物には、その環境のPyTorchと推論用ライブラリが含まれます。

```powershell
python -m pip install -r packaging/requirements-build.txt
# PyTorch公式ページで選んだコマンドを実行
make
```

Inno Setup 7 をインストールし、`make installer` を実行すると、既存の `dist/Crustel` から `Output/CrustelSetup-<バージョン>.exe` を再生成できます。アプリを変更した場合は、先に `make build` を実行してください。Inno Setup のインストール先が異なる場合は `make installer ISCC="C:\Tools\Inno Setup 7\ISCC.exe"` のように指定します。

### Qt ライブラリの差し替えと配布

Windows 版はフォルダー形式です。Qt、PySide6、Shiboken6 は LGPLv3 で利用し、Python モジュール、DLL、プラグインを exe の外に配置します。[差し替え手順](licenses/Qt-LGPL.txt) と配布物の `licenses/Qt-runtime.json` を参照してください。アプリを終了してフォルダーをバックアップし、`_internal/PySide6` と `_internal/shiboken6` を同じ構成の互換版に置き換えます。アプリの再ビルドは不要です。

GitHub Actions の配布用 ZIP には `licenses/sources` に Qt と Qt for Python のソースアーカイブを含めます。手元で同じ構成を用意するには、未変更の公式 PySide6 Essentials を使い、ビルド後に `python scripts/qt_sources.py` を実行します。独自ビルドの配布時には変更を含む対応ソースとビルド手順を別途確認してください。

## ファイル構成

```text
Crustel/
├── crustel_launcher_gui.py  # GUIの起動
├── crustel/
│   ├── ui/                  # メイン画面、ビューアー、テーマ、Qt共通部品
│   ├── analysis/            # 画像分類、類似画像検索、ワーカー
│   ├── core/                # 設定、翻訳、画像情報、外部処理の実行
│   └── collection/          # コレクションの保存と発見の判定
├── image_actions/           # 画像に対する追加操作
├── config/                  # 設定とタグ推定モデルの一覧
├── packaging/               # PyInstaller、Inno Setup、ビルド用依存関係
├── build/                   # バージョン情報とインストーラー定義（自動生成）
├── scripts/                 # ビルドと配布用のスクリプト
├── tests/                   # 自動テスト
├── assets/                  # アイコン
├── locales/                 # 7言語の表示文
├── README.md
├── README.en.md
└── LICENSE
```

GUIから使うほか、`cluster_2tier.py`と`find_similar_images.py`はPowerShellから個別に実行できます。次のコマンドはプロジェクトのルートフォルダーで実行してください。

### カテゴリ分け（`cluster_2tier.py`）

`cluster_2tier.py`は選択したWDモデルでタグを推定し、内蔵ルールで画像を分類します。タグ特徴量と分類結果をDBに保存します。初回はモデルのダウンロードにインターネット接続が必要です。

「設定」でタグ付けモデルを選び、「再ダウンロード」を押すと、表示中の保存先にモデルの重み・設定・タグ一覧を取得し直します。ダウンロードは設定の保存前に実行されます。既存画像の解析結果も更新するには、設定を保存してから「全件再解析」を実行してください。

「全件再解析」は選択中のモデルで対象フォルダの全画像を解析し、完了時に古い解析キャッシュを新しい結果で置き換えます。ダウンロード済みのモデル本体や他のモデルのDBは削除しません。CLIでは `--no-cache` を指定します。

「設定」→「タグ付けモデル」でモデルを選び、保存後に「分類を実行」を押します。GUIはモデルごとに別のDBを使います。CLIでは `--tag-model SmilingWolf/wd-swinv2-tagger-v3` のように指定し、モデルごとに別の `--db` を使ってください。

選択肢は [tag_models.json](config/tag_models.json)（配布版は Crustel.exe と同じ場所）で管理します。timm で読み込める WD 互換モデルで、出力順に対応する `selected_tags.csv` を含む Hugging Face リポジトリの ID を配列に追加し、再起動してください。先頭が初期値です。保存済みの選択が一覧にある場合はそちらを優先します。

```powershell
python -m crustel.analysis.cluster_2tier --input "D:\Pictures\Images" --db "D:\Pictures\Images\Cache\image_features.npz"
```

### 類似ピックアップ（`find_similar_images.py`）

`find_similar_images.py`は指定した画像に似た画像を検索します。先に`cluster_2tier.py`を実行してタグ特徴量DBを作成してください。見た目の特徴量は初回に計算して`--vis-db`の場所へ保存します。

```powershell
python -m crustel.analysis.find_similar_images "D:\Pictures\Images\sample.png" --db "D:\Pictures\Images\Cache\image_features.npz" --vis-db "D:\Pictures\Images\Cache\visual_features.npz" --top 20
```

## ライセンス

Crustel は [Apache License 2.0](LICENSE) で公開しています。

「ヘルプ → ライセンス一覧」で同梱ライブラリのライセンスを確認できます。exe 版はビルドのたびに、PyInstaller が収集したファイルとインストール済みパッケージの記録を照合して一覧を生成します。ライブラリを追加・削除したら `make build` で再ビルドしてください。Python 版では `packaging/requirements-build.txt` に記載されたインストール済みパッケージを表示します。

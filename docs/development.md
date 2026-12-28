<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crustel 開発ガイド

[操作マニュアル](index.md)

## 必要なもの

**CPU 版を起動してテストする場合**は、Windows x64 と [uv](https://docs.astral.sh/uv/) を用意してください。`uv sync --locked` が Python 3.15 と必要なパッケージをまとめて用意します。

| 目的 | 追加で必要なもの |
| --- | --- |
| NVIDIA GPU 版を起動する | NVIDIA GPU、CUDA 13.2 対応ドライバー、GNU Make |
| EXE をビルドする | GNU Make（PyInstaller は uv で導入済み） |
| インストーラーを作る | ビルド環境と Inno Setup 7 |

uv の代わりに pip を使う場合は、64 ビット版の Python 3.15 と pip を用意してください。

初回のセットアップと画像解析にはインターネット接続が必要です。

## 開発ツールのインストール

PowerShell で `winget --version` を実行します。コマンドが見つからない場合は、Microsoft Store で [アプリ インストーラー](https://learn.microsoft.com/ja-jp/windows/package-manager/winget/) をインストールまたは更新し、PowerShell を開き直します。

### まず uv を入れる

```powershell
winget install --id astral-sh.uv -e
```

PowerShell を開き直し、`uv --version` でバージョンが表示されれば準備完了です。**CPU 版を試すだけなら、[ソースから起動](#ソースから起動)に進んでください。**

### 目的に応じて追加するツール

| ツール | インストール方法 | 確認方法 |
| --- | --- | --- |
| [GNU Make](https://github.com/microsoft/winget-pkgs/tree/master/manifests/e/ezwinports/make) | `winget install --id ezwinports.make -e` | PowerShell を開き直して `make --version` |
| [NVIDIA ドライバー](https://www.nvidia.com/ja-jp/drivers/) | 使用中の GPU と Windows のバージョンを選び、ダウンロードしたファイルを実行 | `nvidia-smi` で GPU 名と CUDA Version（13.2 以上）を確認 |
| [Inno Setup 7](https://jrsoftware.org/isdl.php) | `winget install --id JRSoftware.InnoSetup.7 -e -s winget -i` | スタートメニューから Inno Setup Compiler を起動 |

## ソースから起動

以下のコマンドは、`pyproject.toml` があるフォルダで PowerShell を開いて実行します。

### CPU 版

```powershell
uv sync --locked
uv run --locked python crustel_launcher_gui.py
```

`make setup` でも環境を同期できます。テストは `uv run --locked python -m unittest discover -s tests` で実行します。

### NVIDIA GPU 版

GPU 版は CPU 版とは別の環境 `.venv-gpu` を使います。

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".venv-gpu"
uv sync --locked --no-group cpu --extra gpu
Remove-Item Env:UV_PROJECT_ENVIRONMENT
.\.venv-gpu\Scripts\python.exe crustel_launcher_gui.py
```

### pip を使う場合

[Python 公式サイト](https://www.python.org/downloads/windows/) から Python 3.15 の Windows installer (64-bit) をダウンロードして実行します。pip と Python ランチャーを有効にし、PowerShell を開き直して仮想環境を作ります。

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip --version
```

[PyTorch のインストール手順](https://pytorch.org/get-started/locally/) で Windows、Pip、CPU または CUDA を選び、表示されたコマンドを実行します。続けて同じ PowerShell で次を実行します。

```powershell
python -m pip install -r packaging/requirements-build.txt
python crustel_launcher_gui.py
```

## コマンドラインで分類・検索

セットアップした環境で実行します。uv を使う場合は `python` を `uv run --locked python` に置き換えてください。

1. 画像を分類し、タグと分類結果を保存します。初回はモデルをダウンロードします。

```powershell
$images = Join-Path ([Environment]::GetFolderPath('MyPictures')) 'Images'
$db = "$images\Cache\image_features.npz"
python -m crustel.analysis.cluster_2tier --input $images --db $db
```

2. 同じ PowerShell で、基準画像に似た画像を最大20件探します。見た目の特徴は初回に計算し、`--vis-db` に保存します。

```powershell
python -m crustel.analysis.find_similar_images "$images\sample.png" --db $db --vis-db "$images\Cache\visual_features.npz" --top 20
```

- 全件再解析には分類コマンドに `--no-cache` を追加します。
- モデルを指定する場合は `--tag-model SmilingWolf/wd-swinv2-tagger-v3` を追加し、モデルごとに別の `--db` を指定します。

## 設定ファイル

Windows 配布版には Python と解析用ライブラリが含まれます。CPU 版の `_internal` は `Crustel.exe` と同じ場所に置いてください。

初回の解析でモデルとタグ一覧をキャッシュ保存先の `models` にダウンロードします。

### 分類とモデルの設定

分類はまず「キャラクター」と「風景・その他」に分かれます。次にクリスマスなどのイベントを優先し、該当しない画像は衣装などで分類します。

- **モデルを変更する** — 「設定 → タグ付けモデル」で選んで保存し、「分類を実行」を押します。解析結果はモデルごとに保存されます。
- **モデルを再取得する** — 「再ダウンロード」を押すと、設定の保存前でも表示中の保存先にモデルを取得します。
- **既存画像を解析し直す** — 設定を保存し、「全件再解析」を押します。完了後に選択中のモデルの解析結果だけを置き換えます。

### 保存先

- **個人設定** は `config/crustel_launcher_settings.json` に保存します。Git の管理対象外です。ファイルがなければルートの旧設定を読み、次回の保存時に新しい場所へ書き込みます。
- **タグ付けモデル** は [config/tag_models.json](https://github.com/TakayunDev/Crustel/blob/main/config/tag_models.json) に追加します。配布版では `Crustel.exe` の横の `tag_models.json` を編集します。WD 互換の timm モデルで、出力順に対応する `selected_tags.csv` を含む Hugging Face リポジトリの ID を指定し、再起動します。保存済みの選択が有効ならそのモデルを、それ以外は先頭のモデルを使います。

## Windows 版のビルド

初回は `make setup` で配布用の CPU 環境を準備します。`.venv-gpu` を有効にしたままでも、次のコマンドは既定で `.venv` を使います。CUDA 版の PyTorch が検出された場合は、`PYTHON` の指定を外して `make setup` を実行し、再ビルドしてください。

| コマンド | 生成物 |
| --- | --- |
| `make build` | 共通アプリを `dist/` に生成 |
| `make installer` | 共通版をビルドし、インストーラーを `Output/` に生成 |

ビルド時に `uv.lock` から Windows 用 wheel の URL と SHA-256 を抽出します。初回起動時に選択した環境のライブラリを PyTorch 公式と PyPI から直接取得します。`python scripts/package_windows.py` は CPU 版を検証します。GPU 版も検証するには環境変数 `CRUSTEL_TEST_GPU=1` を設定します。

インストーラーには Inno Setup 7 が必要です。場所を指定する場合は `make installer ISCC="C:\Tools\Inno Setup 7\ISCC.exe"` を使います。

アプリや依存パッケージを変更したら、インストーラー作成前に再ビルドします。同梱ライセンス一覧も更新されます。ソース版の一覧は `packaging/requirements-build.txt` にあるインストール済みパッケージが対象です。

### Qt の差し替えと配布

Windows 版はフォルダー形式です。Qt、PySide6、Shiboken6 は LGPLv3 で利用し、Python モジュール、DLL、プラグインを exe の外に配置します。[差し替え手順](https://github.com/TakayunDev/Crustel/blob/main/licenses/Qt-LGPL.txt) と配布物の `licenses/Qt-runtime.json` を参照してください。アプリを終了してフォルダーをバックアップし、`_internal/PySide6` と `_internal/shiboken6` を同じ構成の互換版に置き換えます。アプリの再ビルドは不要です。

配布には CPU 環境（`uv sync --locked`）を使います。GPU ランタイムは別途取得します。GitHub Actions と `make installer` は、バージョンが一致する上流ソース5件を `licenses/sources` に取得します。手動ビルドでは PyInstaller 実行後、ZIP またはインストーラーを作る前に `python scripts/qt_sources.py` を実行してください。

ライセンス本文の欠落、Qt ソースの不足、チェックサムの不一致、NVIDIA DLL の混入を検出すると配布処理を停止します。ライブラリ更新時は、配布元の条件と表示義務を再確認してから `crustel/core/license_catalog.py` の補完対象を更新してください。独自ビルドの Qt を配布する場合は、対応するソース、変更内容、ビルド手順を別途用意してください。自動検査だけではライセンスへの適合を保証できません。

AI モデルの配布元と条件は[第三者ライセンス](licenses.md)を参照してください。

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
├── docs/                    # 開発ガイド
├── scripts/                 # ビルドと配布用のスクリプト
├── tests/                   # 自動テスト
├── assets/                  # アイコン
├── locales/                 # 7言語の表示文
├── README.md
├── README.en.md
└── LICENSE
```

[チュートリアル画像の差し替え](https://github.com/TakayunDev/Crustel/blob/main/assets/tutorial/README.md)

## マニュアルのプレビュー

リポジトリのルートで、アプリとは別の Python 3.13 環境を使います。

```powershell
uv venv --python 3.13 tmp/docs-env
uv pip install --python tmp/docs-env/Scripts/python.exe -r packaging/requirements-docs.txt
tmp/docs-env/Scripts/python.exe -m mkdocs serve
```

http://127.0.0.1:8000/Crustel/ を開き、日英のファイルを対で編集します。例は `docs/viewer.md` と `docs/viewer.en.md` です。

初回のみ **Settings → Pages → Build and deployment → Source** で **GitHub Actions** を選びます。main でドキュメントが変更されると自動公開します。プルリクエストではビルドのみ行います。

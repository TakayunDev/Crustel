# Crustel 画像管理・類似検索・カテゴリ分け ランチャー
[日本語](README.md) | [English](README.en.md)

Crustel のスクリーンショットや画像を管理するためのシングルウィンドウ GUI ランチャーです。
フォルダ単位／タイル一覧／単体表示のビューア、類似画像検索（`find_similar_images.py` 連携）、2階層カテゴリ分類（`cluster_2tier.py` / `cluster_2tier.py` 連携）、パンくずナビゲーション、JP / EN 多言語切替、OS テーマ（ダーク／ライト）自動追従に対応しています。

## 主な機能

* **3 ペイン構成の GUI (`crustel_launcher_gui.py` / `ui_panes.py`)**

  * **画像ビューア (`ViewerPane`)**: フォルダ一覧・タイルグリッド・単体画像表示の切替、遅延サムネイル読込、履歴の「戻る／進む」（ボタン・`Alt+←`/`Alt+→`・マウスサイドボタン対応）を備えています。

  * **類似ピックアップ (`PickerPane`)**: 基準画像パスまたは検索語を指定し、`alpha`・`top` パラメータで類似画像を検索。検索結果のタイル表示、左ビューアへの反映、選択画像の保存先コピーが可能です。

  * **カテゴリ分け (`ClassifierPane`)**: ドライラン対応の 2 階層カテゴリ分類を実行し、出力フォルダ構成をツリー表示。クリックしたフォルダを左ビューアで直接開けます。

* **パンくずナビゲーション**

  * ビューア上部にコンパクトなリンクバーを表示し、フォルダ一覧・サブフォルダ階層・検索結果・表示中ファイル名へワンクリックで移動できます。

* **右クリックコンテキストメニュー**

  * ビューア（タイル／単体表示）や検索結果タイル上で右クリックすると、「この画像で類似検索」「このフォルダを開く」「この画像を基準に再検索」などを素早く呼び出せます。

* **JP / EN 多言語対応 (`i18n_manager.py` / `locales/`)**

  * トップバーの `JP` / `EN` 切替で UI 文言を即時変更し、選択した言語は設定ファイルに保存されます。

* **OS テーマ追従 (`theme_manager.py`)**

  * Windows のダーク／ライトテーマ設定を検知し、`ttk` スタイルやキャンバス背景色を自動反映します。

## ディレクトリ構成

```
Crustel画像分類/
├── crustel_launcher_gui.py        # エントリポイント・メインウィンドウ
|-- assets/crustel.ico # window icon
├── config_manager.py             # 設定の読込・保存・パス解決
├── app_logic.py                  # 画像スキャン・サムネイル生成・サブプロセス実行・ツリー集計
├── i18n_manager.py               # 多言語カタログ読込・t() 翻訳関数・切替通知
├── theme_manager.py              # OS テーマ検出・ttk スタイル適用・監視
├── ui_panes.py                   # 設定ダイアログ・ViewerPane・PickerPane・ClassifierPane
├── find_similar_images.py        # 類似画像検索スクリプト（外部連携）
├── cluster_2tier.py       # 2階層カテゴリ分類スクリプト（環境により cluster_2tier.py）
|-- crustel_launcher_settings.json # user settings (generated)
├── locales/
│   ├── ja.json                   # 日本語メッセージ定義
│   └── en.json                   # 英語メッセージ定義
└── README.md
```

## 必要環境

* **OS**: Windows（OS テーマ自動検知やマウスサイドボタンポーリングに `winreg` / `ctypes` を利用）

* **Python**: Python 3.10 以上（3.13 での動作を確認済み）

* **GUI 本体パッケージ**:

  * `tkinter`（Python 標準添付）

  * `Pillow`（`PIL`）

* **外部連携スクリプト向けパッケージ**（類似検索・カテゴリ分類を使用する場合）:

  * `torch`

  * `timm`

  * `huggingface_hub`

  * `numpy`

  * `pandas`

  * `Pillow`（`PIL`）

  * `tqdm`

## インストール方法

1. **Python と `tkinter` の確認**
   PowerShell を開き、Python がインストールされていることと、`tkinter` が利用できることを確認します。

   ```
   python --version
   python -m tkinter
   ```

   `python -m tkinter` を実行して小さなテストウィンドウが表示されれば準備完了です。

2. **GUI 本体の依存ライブラリ（Pillow）のインストール**
   画像のサムネイル生成や単体表示に使用する `Pillow` をインストールします。

   ```
   pip install --upgrade Pillow
   ```

3. **外部連携スクリプトの依存ライブラリをインストール（類似検索・カテゴリ分類を使う場合）**
   `find_similar_images.py` や 2 階層分類スクリプトを実行する場合は、必要なライブラリを導入します。GPU 環境に合わせる場合はお使いの CUDA 環境に合わせた `torch` を導入してください。

   ```
   pip install --upgrade torch
   pip install --upgrade timm huggingface_hub numpy pandas pillow tqdm
   ```

4. **ランチャーファイルの配置**
   作業用フォルダ（例: `D:\Documents\Crustel画像分類`）を作成し、以下のファイルとフォルダを配置します。

   * `crustel_launcher_gui.py`
   * `assets` folder (window icon)

   * `config_manager.py`

   * `app_logic.py`

   * `i18n_manager.py`

   * `theme_manager.py`

   * `ui_panes.py`

   * `locales\ja.json`

   * `locales\en.json`

5. **連携スクリプトの配置（類似検索・カテゴリ分類を使う場合）**
   同じフォルダに `find_similar_images.py` と 2 階層分類スクリプト（`cluster_2tier.py` または `cluster_2tier.py`）を置きます。

   * 2 階層分類スクリプトのファイル名が `cluster_2tier.py` になっている場合は、`config_manager.py` の `CLASSIFY_SCRIPT` を `cluster_2tier.py` に合わせるか、スクリプト名を合わせてください。

6. **初回起動とパス設定**
   PowerShell でフォルダに移動して起動します。

   ```
   cd "D:\Documents\Crustel画像分類"
   python crustel_launcher_gui.py
   ```

   起動後、左上の **設定** ボタンから画像フォルダー、キャッシュ保存先、特徴 DB 名を設定して **保存** します。

## 使い方

1. 設定画面で画像フォルダーとキャッシュ保存先を設定します。

2. 左側の **画像ビューア** でフォルダやタイルを選択・ダブルクリックして閲覧します（パンくずリンクや「戻る／進む」で階層移動可能）。

3. 画像やタイルを右クリックするか、ビューア上部の **類似検索へ** / 右上の **類似ピックアップ** から類似画像を検索します。

4. 右下の **カテゴリ分け（2階層）** でドライランまたは分類を実行し、ツリーに表示されたフォルダをクリックして左ビューアで確認します。

## トラブルシューティング

* **起動時にウィンドウが一瞬で消える場合**:

  * PowerShell で `python crustel_launcher_gui.py` を直接実行し、コンソールに出力される `Traceback` を確認してください。

  * `config_manager.py` が最新版でない場合、`LauncherSettings` のメソッド不足（`cache_path` など）で起動時に終了することがあります。

* **言語切替が反映されない場合**:

  * `locales\ja.json` と `locales\en.json` が UTF-8 で保存されており、JSON 構文エラーがないか確認してください。

* **外部スクリプト実行時に `ModuleNotFoundError` が出る場合**:

  * `torch`、`timm`、`huggingface_hub`、`numpy`、`pandas`、`pillow`、`tqdm` が現在の Python 環境にインストールされているか確認してください。

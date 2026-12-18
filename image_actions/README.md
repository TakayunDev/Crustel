<!-- SPDX-FileCopyrightText: 2026 Crustel contributors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 画像の右クリック操作を追加する

`image_actions/` 直下に Python モジュールを作り、`ACTIONS` に `ImageAction` を登録します。ファイル名が `_` で始まるモジュールは自動登録の対象外です。既存の実装例は `explorer.py` と `vrchat.py` にあります。

## メタデータと連動する例

次の例を `image_actions/catalog.py` に保存すると、メタデータ内の `item-123` などがリンクになり、画像の右クリックメニューにも同じ操作が表示されます。実際に使用するサービスのURLとID形式に合わせて変更してください。

```python
import re
import webbrowser
from . import ImageAction


def open_item(path, value):
    webbrowser.open(f"https://example.org/items/{value}")


ACTIONS = (
    ImageAction("common.open_item", open_item, re.compile(r"\bitem-[0-9]+\b")),
)
```

- 第1引数は表示名の翻訳キーです。`locales/*.json` に追加します。翻訳がない場合はキー自体が表示されます。
- 第2引数の関数には対象画像のパスと一致した文字列が渡されます。外部ページを開く場合は値をIDの形式に限定し、リンク先のドメインはコード内で指定してください。
- 第3引数の正規表現を省略すると、画像の右クリックメニューに常時表示され、関数には空文字列が渡されます。
- 第4引数には `str.lower` などの正規化関数を指定できます。同じ操作で正規化後の値が同じ場合、メニューには1回だけ表示されます。

Python 版はアプリを再起動すると反映されます。exe 版は `make build` で再ビルドするとモジュールが自動で同梱されます。モジュールはアプリと同じ権限で実行されるため、信頼できるコードだけを追加してください。

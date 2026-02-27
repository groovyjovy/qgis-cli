# qgis-auto

外部プロセス（CLIやAIエージェント）からQGISを操作するためのツール。QGISプラグイン（ソケットサーバー）とCLIクライアントの2つで構成される。

## アーキテクチャ

```
ターミナル                         QGIS
$ qgis-ctl widget click --text OK
      │                            ┌─────────────────────┐
      └── TCP (localhost:9876) ──▶ │ qgis_auto_plugin    │
          JSON                     │  ├─ widget操作 (Qt)  │
                                   │  └─ exec (PyQGIS)   │
                                   └─────────────────────┘
```

PyQGISはQGISプロセス内でしか動作しないため、プラグインがソケットサーバーとして中継する。

## セットアップ

### CLIツール

```bash
cd qgis-auto
uv venv && uv pip install -e .
```

### QGISプラグイン

```bash
ln -s "$(pwd)/qgis_auto_plugin" \
  "$HOME/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/qgis_auto_plugin"
```

QGISを起動 → Plugins → Manage and Install Plugins → 「Show also experimental plugins」にチェック → 「QGIS Auto」を有効化 → ツールバーのボタンをクリック → Start Server

## コマンド

3つだけ。

### ping

```bash
qgis-ctl ping
```

### exec

任意のPyQGISコードを実行。`iface`, `QgsProject`, `plugins` 等が使える。

```bash
# レイヤー一覧
qgis-ctl exec "
for id, l in QgsProject.instance().mapLayers().items():
    print(f'{id}: {l.name()}')
"

# XYZタイル追加
qgis-ctl exec "
uri = 'type=xyz&url=https://cyberjapandata.gsi.go.jp/xyz/std/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmin=0&zmax=18'
layer = QgsRasterLayer(uri, '地理院タイル', 'wms')
QgsProject.instance().addMapLayer(layer)
"

# Processing実行
qgis-ctl exec "
import processing
processing.run('native:buffer', {'INPUT': 'layer_id', 'DISTANCE': 100, 'OUTPUT': 'memory:'})
"
```

### widget

QGISのGUIをPlaywrightのように操作する。プラグインのAPIを知らなくても、画面に見えているものは何でも操作できる。

```bash
# メニュー/ツールバーのアクション一覧
qgis-ctl widget actions
qgis-ctl widget actions --filter "Buffer"

# メニュー項目をクリック
qgis-ctl widget click --action "プラグイン(P) > QGIS Auto > QGIS Auto"

# ボタンをクリック
qgis-ctl widget click --text "OK"

# ウィジェット検索
qgis-ctl widget find --text "ログアウト"
qgis-ctl widget find --class QPushButton

# テキスト入力
qgis-ctl widget fill "100" --name "distanceInput"

# チェックボックス
qgis-ctl widget check --text "ラベルを表示"
qgis-ctl widget check --text "ラベルを表示" --uncheck

# ウィジェットツリーのダンプ
qgis-ctl widget tree
qgis-ctl widget tree --dialogs  # 開いているダイアログのみ

# ダイアログ一覧
qgis-ctl widget dialogs
```

## ブラウザパネル操作の例

QGISのブラウザパネル（データソースツリー）は `exec` 経由で操作する。

```bash
# ツリーのルートアイテムを列挙
qgis-ctl exec "
from qgis.PyQt.QtWidgets import QTreeView, QDockWidget
dock = iface.mainWindow().findChild(QDockWidget, 'Browser')
tv = dock.findChild(QTreeView)
model = tv.model()
for i in range(model.rowCount()):
    print(f'[{i}] {model.data(model.index(i, 0))}')
"

# ノードを展開してダブルクリック（レイヤー追加）
qgis-ctl exec "
from qgis.PyQt.QtWidgets import QTreeView, QDockWidget
dock = iface.mainWindow().findChild(QDockWidget, 'Browser')
tv = dock.findChild(QTreeView)
model = tv.model()
target_idx = model.index(17, 0)  # 対象ノードのインデックス
tv.expand(target_idx)
"

sleep 2  # 遅延ロード待ち

qgis-ctl exec "
from qgis.PyQt.QtWidgets import QTreeView, QDockWidget
dock = iface.mainWindow().findChild(QDockWidget, 'Browser')
tv = dock.findChild(QTreeView)
model = tv.model()
parent = model.index(13, 0)
child = model.index(0, 0, parent)
tv.doubleClicked.emit(child)
"
```

## 注意事項

- QGISのPythonは3.9.5。`exec`で送るコードに `X | Y` 型ヒント等の3.10+構文は使えない
- `exec`で重い処理（ネットワークI/O等）を実行するとQGISのUIがフリーズする
- ブラウザパネルの `expand()` 後は遅延ロードのため `sleep` が必要な場合がある

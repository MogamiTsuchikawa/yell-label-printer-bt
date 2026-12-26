# yell-label-printer-bt

[English](README.en.md)

Yellのラベルプリンター **YMP-04** に、パソコンからBluetooth LE(BLE)で直接印刷するPythonツールです。スマホアプリもペアリングも要りません。

![「こんにちは」の印刷イメージ](docs/preview.png)

*`--preview` で書き出した画像を横向きにしたもの*

## 必要なもの

- YMP-04 と、BLEが使えるパソコン
- [uv](https://docs.astral.sh/uv/)(依存パッケージは初回実行時に自動で入ります)

## 使い方

```sh
git clone https://github.com/MogamiTsuchikawa/yell-label-printer-bt.git
cd yell-label-printer-bt

uv run yell_print.py info                           # 型番・電池残量・状態
uv run yell_print.py text "こんにちは" --size 50    # 文字
uv run yell_print.py text "1行目\n2行目" --size 36  # 複数行
uv run yell_print.py image photo.png                # 画像
uv run yell_print.py test                           # テストパターン
```

プリンターの電源を入れ、スマホアプリとの接続を切ってから実行してください。macOSでは、初回にターミナルのBluetooth使用許可を求められることがあります。

| オプション | 対象 | 説明 |
|---|---|---|
| `--preview out.png` | text / image / test | 印刷せず、画像に書き出す |
| `--label-length 40` | text / image / test | ラベルの長さ(mm)。超えると警告(印刷は続行) |
| `--size 50` | text | 文字サイズ(ドット)。省略するとテープ幅いっぱい |
| `--font path` | text | フォントファイル。省略するとOSの日本語フォントを探す |
| `--name NAME` | すべて(サブコマンドの前に置く) | BLE名が `YMP-04_BLE` でないとき |

印字できる幅は12mm(96ドット、8ドット/mm)です。文字はテープの長手方向に並び、画像は長辺がテープに沿うよう自動で回転します。

## 動作確認の状況

| 項目 | 状況 |
|---|---|
| YMP-04(ファームウェア 2.0.4)+ macOS | 1行の文字印刷を実機で確認 |
| 複数行・画像 | 実機では未確認(画像の生成と送信データは自動テスト済み) |
| Windows / Linux | 未確認。使用ライブラリの [bleak](https://github.com/hbldh/bleak) は対応 |
| 別の個体・別のファームウェア | 未確認 |

動いた、動かなかったという報告を歓迎します。

## 困ったとき

- **`not found` と出る:** 電源と距離を確認し、スマホアプリを終了してください。
- **縦縞になる、模様が崩れる:** 変換表が合っていない可能性があります。[測り直し](docs/PROTOCOL.md#変換表の測り直し)ができます。
- **`no Japanese font found` と出る:** `--font` でフォントを指定してください。

## しくみ

YMP-04は、画像データを1バイトごとに固定の表で置き換えてから印字します。普通に画像を送ると崩れるのはこのためで、このツールは逆変換したデータを送っています。表は、全256値を並べたチャートを印刷し、その写真から求めました。

BLEの仕様と調べ方は [docs/PROTOCOL.md](docs/PROTOCOL.md) にまとめています。

## 開発

```sh
uv run pytest tests/test_yell_print.py   # 数秒
uv run pytest tests/test_calibrate.py    # 約1分。写真から表を再計算する
```

どちらもプリンターは不要です。

## 謝辞

同系統のプリンターを解析した [0xMH/fichero-printer](https://github.com/0xMH/fichero-printer) と [dimer47/PocketPrinter5890](https://github.com/dimer47/PocketPrinter5890) の資料を参考にしました。

## 免責

個人による非公式のツールで、メーカーとは関係ありません。製品名は各社の商標です。自己責任で使ってください。

## ライセンス

[MIT](LICENSE)

# ChatGPTからの引き継ぎ
## v0.27.0
`mr rules` で判定順とルールを表示する。依頼文ルールは分類器と同じ定義から出力し、`--patterns` で正規表現を追加表示する。Codex の起動や設定ファイルの読み込みは不要。

## v0.26.2
保存済み会話の再開時に、Codex App Server の `thread/turns/list` から依頼と回答を古い順に表示する。旧サーバー向けに `thread/read` での取得も扱う。番号選択、ID 指定、`--last`、`/resume`、異常終了後の復旧で同じ再開処理を使う。モックと疑似端末で履歴の表示順と入力の継続を確認。Codex 実アカウントと Herdr での手動確認は未実施。

## v0.26.1
Ubuntu 26.04 を CI のテスト行列に追加。Ubuntu 24.04 と macOS Intel を維持し、配布物の作成・公開は従来どおり Ubuntu 24.04 で1回だけ実施。pytest 173件・69サブテストと行列11通りの構成確認に成功。actionlint v1.7.12 は ubuntu-26.04 の未知ラベル警告のみ。GitHub 上での実行は未確認。

## v0.26.0
.github/workflows/ci.yml に Linux・macOS Intel の回帰テスト、バージョン照合、GitHub Release 作成、Slack 通知を集約。リリース前に配布物を検証する。Actions 上での初回受入は main への push 後。リリース公開はタグ push で実行。Slack は GitHub の SLACK_WEBHOOK_URL が必要で、ローカルの .env は使用しない。
Intel Mac・Python 3.15.3 で pytest 173件・69サブテスト、uv lock --check、actionlint、両配布物のインストールと SHA256SUMS 照合に成功。Slack はモック、公開コマンドは模擬 gh でタグ移動時の停止と引数を確認。GitHub 上の各ランナー、実リリース、Slack 実送信は未確認。

## v0.25.1
mr chat が起動時に読んだ設定を使い続ける問題を修正。通常チャットは次の依頼・/model・/compact で再読込。再開直後の表示と Router 行も修正。既存の v0.25.0 以前のプロセスは一度再起動が必要。light を Luna から Sol に変更するテストで同一スレッドの turn/start をモック検証。実設定の light は gpt-6.2-sol / low で自動・手動の dry-run とも一致。pytest 163件・69サブテスト、uv lock --offline --check 成功。Codex 側での実際のモデル割り当ては未確認。

## v0.25.0
mr config show / edit / set / reset、mr models、zsh 補完を実装。設定の検証と保存は model_router/settings.py に集約。プロジェクト上書きは表示のみで変更先は共通設定。標準的な TOML テーブル形式以外は edit で変更する。CLI 0.180.0 の同梱カタログで models の表示を確認。アカウント別利用可否と Linux での手動受入は未確認。オフライン pytest 161件・69サブテスト、uv lock --check 成功。一時コピーで通常・編集可能インストールの両方で set → plan → reset を確認。ユーザーの config.toml は変更していない。

## v0.24.0
Git 分岐エラーの原因分析を light [documents] から standard [diagnosis] に修正し、social-downloader で mr plan --debug の medium 判定を確認。再発・未解決、開発指示、/goal とログ分離のテストを追加。pytest 148件・69サブテスト、uv lock --offline --check、mr --version が成功。実アカウントへの送信なし。ログ形式はルールで判別するため、同じ行に依頼とログが混在する場合や独自形式には誤判定の余地がある。

## v0.23.0
mr completion zsh と shell/_mr を追加。パッケージ内の model_router/completions/_mr を共用する。zsh 標準の myrepos 補完と名前が重なるため compinit 後の登録を推奨。macOS の zsh 5.9 で実際の Tab 入力を疑似端末から確認。オフラインの pytest 144件・69サブテスト、uv lock --check、mr --version が成功。Linux での手動確認は未実施。ユーザーのシェル設定は変更していない。

## v0.22.0（フェーズ1）
公式使用枠の時系列、消費予測、自動節約、回復通知、コンテキスト管理、/migrate、復旧メニュー、--last を実装。設定・操作・保存項目は README 参照。既定では自動節約と圧縮の自動確認は無効。既存の SQLite に samples と recovery を追加し、本文やアカウントIDを記録しない。オフラインで pytest 141件・69サブテスト、uv lock --check、mr --version が成功。別プロセスの異常終了を再現して検証。
実アカウントの予測精度・回復通知、Slack 実配信、実際の圧縮と文書更新、Herdr・Linux の手動受入は未実施。回復通知はプロセスごとで重複し得る。引き継ぎ文書の更新検出はサイズと更新時刻を使用する。Git タグ作成・配布は未実施。

## v0.18.0（v0.11.0〜v0.18.0）
会話切替、SQLite 履歴、公式使用枠とローカル統計、確認付き昇格、圧縮・要約・引き継ぎ、節約モード、複数プロジェクト監視、Git 差分と下部表示を追加。使い方と保存する項目は README 参照。Codex CLI 0.180.0 の生成型を確認。オフラインの pytest 125件・69サブテスト、uv lock --check、mr --version が成功。各版の変更は CHANGELOG に記録。通常と TERM=dumb の疑似端末で2プロジェクトの同時表示と終了後の登録解除を確認。簡易端末の終了時に停止したため、TERM=dumb では readline を有効にしない。
次の受入では実アカウントの thread/list、使用枠の取得、圧縮、引き継ぎ結果、Herdr の複数ペイン、Linux での表示を確認する。実際の使用枠を消費する確認は未実施。Git タグ作成と配布は未実施。

## v0.10.0
ID なしの `mr chat --resume` に thread/list を使用。選択後は従来の再開処理で再検証する。実アカウントと Herdr での手動確認は未実施。

## v0.9.1
TikTok のログを含む依頼が light に落ちる現象を再現し、分類ルールと回帰テストを追加。social-downloader のブラウザ中断原因は未確認。

## v0.9.0
通常の `mr chat` に Slack Incoming Webhook 通知を追加。Codex ターンの正常完了と、送信確認・Codex 承認の待機時間超過を通知する。既定の待機時間は60秒。設定は README を参照。Webhook URL は起動時にプロセス環境から取り除き、子プロセスへ引き継がない。pytest 92件・69サブテストとオフラインのロックファイル確認に成功。Slack 実チャンネルへの配信は未確認。

## v0.8.1 (2026-12-30)
Herdr 内（`HERDR_ENV=1`、pane ID と Herdr binary path がある場合）に `custom:model-router` のライフサイクル状態を報告。応答完了と承認待ちでは Herdr 通知も表示する。報告失敗はチャットを止めない。Herdr 0.9.5 の CLI help と公式連携資料でコマンド形式を確認。pytest 84件・69サブテスト、uv lock --offline --check 成功。テストでは Herdr 環境変数を隔離。Herdr 実画面での通知・サイドバー表示は未確認。

## v0.8.0 (2026-12-30)
mr chat の入力欄とステータスを端末下部へ寄せるレイアウトを追加。既存の疑似端末テストで編集・リサイズ・端末復元を含めて pytest 79件・69サブテスト成功。uv lock --offline --check 成功。実 Terminal、Herdr、Linuxでの手動受入は未確認。

## v0.7.1 (2026-12-30)
mr chat の待機状態を「入力待ち · Enterで送信」と表示し、応答完了と承認要求に端末ベル通知を追加。通知音の再生は端末設定に依存。pytest と uv lock --check は未実施。

## 背景
ユーザーはChatGPT Plusの5時間共有使用枠がボトルネック。social-downloader、home-inventory、price-watcher等をGit管理し、ChatGPTで企画、Codex CLIで実装、Herdrで複数プロジェクトを管理する運用へ移行したい。MacBook Pro Intel x86_64、macOS 15系、uv、zshを利用。Herdr GUIはARM専用というインストールエラーが発生した。TUIの実動作とCodexのインストール状況は未確認。
## 決定事項
軽い作業は軽量モデル、通常開発は中程度、難しい設計・障害対応は高推論。Web版InstantとCLIの使用枠は同一の扱いではない。CLIのモデル切替で別枠が得られるわけではない。過去に例示されたモデル名・消費倍率は実装上の確定値ではない。
## 次の作業
このリポジトリは仕様スターターであり実装は未着手。SPECとROADMAPを確認し、実環境のCodex CLIを調査してv0.1.0を実装する。ユーザーが望むのは自動モデル選択、必要時の昇格、履歴、使用量管理、Herdrとの併用。モデル選択に余計なAI呼び出しを使わないことを優先する。

## v0.1.0 実装後（2026-12-29）
上記の未着手時点の記録を更新。README に実行方法を記載。Darwin x86_64、Python 3.15.3、uv 0.12.10、codex-cli 0.180.0。両 help と version を確認（PATH alias 作成に権限警告）。実ユーザー設定・認証情報は参照せず。PyPI の名前解決失敗で pytest 未導入、unittest で10件成功。実セッション起動と引数区切りの実機確認は事前許可待ち。Linux、Herdr、モデル利用可否は未確認。Git 未初期化。レビュー後に次版を検討。推論設定・プロジェクト上書きは v0.3.0 予定。

## v0.3.0（2026-12-29）
依頼により v0.2.0 の AI 分類器は保留。モデル・推論・プロジェクト設定を実装。README に仕様を記載。uv 環境で unittest 18件成功。pytest は PyPI DNS エラー。CLI 0.180.0 の --config は非推奨で推論専用起動引数はヘルプに見当たらず、今後の変更に注意。実セッション・対応モデル・Linux・Herdr は未検証。Git 未初期化。

## v0.3.1
uv_build と project.scripts で mr を配布。実装は model_router/cli.py、mr.py は互換起動用。設定例は配布用コピーと同期すること。隔離先への uv tool install -e . と通常インストールを検証。既存 .venv で pytest 19件成功、uv lock --check 成功。ユーザーの通常のツール領域への導入と Codex 実セッションは未実施。

## v0.4.0
依頼により mr chat を先行追加。従来予定の失敗分類・昇格・再開は未着手。pytest 25件成功。zsh は疑似端末と模擬コマンドで確認。シェル設定ファイルは未変更。実セッションは未検証。

## v0.5.0
プロンプト単位の選択を先行。SQLite は未着手。codex-cli 0.180.0 の生成スキーマと公式資料を参照。App Server は実験的。pytest 34件成功。次は許可を得て実アカウントでスレッド継続・モデル切替・承認を確認する。純正画面は --native。標準のモデルIDは未指定。入力は1行ずつ、複数行貼り付けに注意。

## v0.5.1
定型の挨拶・日常会話を light に分類。個人用 config.toml の light に同梱カタログで確認した gpt-6-luna / low を指定。配布設定は変更なし。pytest 37件成功。アカウントでの利用可否は未確認。

## v0.5.2 (2026-12-29)
旧版の現在地では「こんにちは」は light。project.default_profile=standard で会話判定を飛ばし、空の model がスレッド開始時のモデルに戻る経路を再現。当時の起動条件は不明。現在は model_router/routing.py で日英ルールを優先し、明示指定を除いて分類不能時に Astra を指定しない。config.toml と同梱設定を Luna/low、Sol/medium、Astra/high に更新。CLI 0.180.0 の codex debug models に各組み合わせあり。実送信と使用枠の削減量は未検証。
mr chat --local --debug で挨拶をローカル処理し、設定と直前の作業を確認可能。新規依頼の判定はルール式のため未知表現に注意。起動済みのセッションは再起動が必要。pytest 47件・60サブテスト、uv lock --check 成功。Git 未初期化。

## v0.5.3 (2026-12-30)
mr chat の ANSI 配色を model_router/display.py に追加。純正テーマとの完全一致は未確認。疑似端末と非端末の表示を検証し pytest 50件・60サブテスト成功、uv lock --check 成功。Codex への実送信なし。

## v0.6.0 (2026-12-30)
mr chat に /paste、構造化された失敗理由、--resume THREAD_ID を追加。Codex CLI 0.180.0 の生成型と公式資料で thread/read、thread/resume、エラー通知を確認。実アカウントでの再開と Herdr 内の動作は未確認。SQLite 履歴、ローカル予算、昇格案内は今後の候補。
pytest 61件・69サブテストと uv lock --check が成功。疑似端末で Ctrl+D による一括送信と、承認前に入力された y の破棄を確認。Codex への実送信なし。

## v0.6.1 (2026-12-30)
不完全な UTF-8 が surrogateescape 経由で孤立サロゲートとして JSON に残る経路を再現。元の入力が壊れた箇所は未特定。入力と RPC 送信前に検査し、通常入力と /paste に readline の行編集を導入。macOS の libedit 疑似端末で日本語編集を確認。pytest 64件・69サブテスト、uv lock --check 成功。Linux、Herdr、実アカウントへの送信は未検証。作業ディレクトリは Git 未初期化。

## v0.6.2 (2026-12-30)
mr chat の通常出力に毎ターン表示される分類・モデル情報が会話を詰まって見せていたため、表示を --debug に集約。入力記号を `›` にし、回答を余白付きブロックに変更。通常 Codex TUI の作業中ツール表示や composer と App Server 方式の差も確認。Codex CLI 0.180.0 では `--no-alt-screen` が inline 表示を提供するが、ターンごとの分類を保ったまま純正 TUI の composer を流用する公開経路は確認できず。Git 未初期化。テストは未実行。

## v0.7.0 (2026-12-30)
通常の mr chat をインライン TUI に更新。model_router/composer.py が prompt_toolkit の編集・下書き・一時表示、display.py が Rich と markdown-it-py の整形、tool_log.py が直近の操作概要を担当する。画面は端末のスクロール履歴を使う。入力履歴はメモリ内のみ。読み取り待ちの間だけ別スレッドで受信し、承認入力と下書きを分離した。CLI 0.180.0 の help、プロジェクト内の生成スキーマと公式 App Server 資料を確認。plan と --dry-run の出力も復旧した。

Darwin x86_64、Python 3.15.3、uv 0.12.10。pytest は読み取りのみの69件と一時ディレクトリを使う9件に分け、全78件・69サブテスト成功。疑似端末で日本語編集、リサイズ、途中入力・承認、Ctrl+C、例外時の端末復元を検証。uv lock --offline --check 成功。オフラインのツール導入テストは依存の wheel が揃った uv キャッシュを使う。旧版の生成物 model_router.egg-info は .uv-cache/model_router-0.3.0.egg-info.backup に退避。CLI、仮想環境のメタデータとロックファイルは 0.7.0。

通常のツール領域にはインストールしていない。直下の ./mr chat --local で挨拶を試せる。実アカウントの通信・再開・承認、macOS Terminal と Herdr での配色・IME・Alt キー、Linux での操作は未確認。README の手動確認手順を参照。通知がない場合は使用枠不明。Git は未初期化でタグも未作成。昇格案内は引き続き版未定。

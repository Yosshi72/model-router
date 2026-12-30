# 開発指示
日本語で説明する。最初に docs/HANDOVER.md と docs/SPEC.md と docs/ROADMAP.md を読む。
Python 3.11以上、uv、pytestを基本とする。macOS Intel と Linux を対象とし、Herdr内の通常のTerminalでも動作させる。
既存ファイルを確認してから変更し、バージョンごとにテストとCHANGELOGを更新する。未確認のCLIオプションやモデルIDを捏造しない。codex --help、codex exec --help、実際の設定と公式資料で確認する。
認証情報を取得・保存・出力しない。Codexの既存認証を利用し、API課金への自動切替は禁止。承認・サンドボックスを迂回しない。自動push禁止。完了時に git add、commit、tag、push のコマンドを一つのブロックで提示する。

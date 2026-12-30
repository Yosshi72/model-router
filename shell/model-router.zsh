# Only route bare interactive launches. Keep all Codex arguments intact.
function codex {
    if (( $# == 0 )) && [[ -t 0 && -t 1 ]]; then
        command mr chat
    else
        command codex "$@"
    fi
}

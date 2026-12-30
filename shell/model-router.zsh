# Only route bare interactive launches. Keep all Codex arguments intact.
function codex {
    if (( $# == 0 )) && [[ -t 0 && -t 1 ]]; then
        command mr chat
    else
        command codex "$@"
    fi
}

# Support sourcing this file either before or after compinit.
() {
    local dir=$1
    (( ${fpath[(Ie)$dir]} )) || fpath=("$dir" $fpath)
    if (( $+functions[compdef] )); then
        autoload -Uz _mr
        compdef _mr mr
    fi
} "${${(%):-%x}:A:h}"

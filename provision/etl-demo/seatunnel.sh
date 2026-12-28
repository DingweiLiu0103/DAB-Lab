#!/bin/bash
# DolphinScheduler runs this task with -c <generated file> and -i name=value.
set -eu
export JAVA_HOME=/opt/st-java
export PATH="$JAVA_HOME/bin:$PATH"
export JAVA_OPTS="-XX:ActiveProcessorCount=2 -Djava.net.preferIPv4Stack=true"
# The native designer emits --deploy-mode client even on a new local node.
# Only the bundled local engine exists here. Pass its mode exactly once.
options=()
while (( $# )); do
    case "$1" in
        -c|--config)
            job=$2
            options+=("$1" "$2")
            shift 2 ;;
        -m|-e|--master|--deploy-mode)
            case "${2:-}" in
                local|client) shift 2 ;;
                *) echo "This demo only supports local SeaTunnel jobs." >&2; exit 2 ;;
            esac ;;
        *) options+=("$1"); shift ;;
    esac
done
# A native trigger has no DAB-generated UUID. Pin its exchange to the actual
# scheduler instance, independent of execution time or directory ordering.
if [[ -n "${job:-}" ]] && head -1 "$job" | grep -q '^# DAB '; then
    read -r _ _ step project workflow instance task day run < "$job"
    if [[ $run == native ]]; then
        [[ $project.$workflow.$instance.$task =~ ^[1-9][0-9]*(\.[1-9][0-9]*){3}$ ]] || exit 3
        [[ $day =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || exit 4
        key=$(printf '%s' "$project.$workflow.$instance" | sha256sum)
        id=${key:0:32}
        if [[ $step == reserve ]]; then
            (set -C; : > "/exchange/dab.$project.$workflow.$instance.$task.$day.$id")
        fi
        sed -i "s|/exchange/staging-native|/exchange/staging-$id|g;s|/exchange/native|/exchange/$id|g" "$job"
    fi
fi
exec /opt/seatunnel/bin/seatunnel.sh -m local "${options[@]}"

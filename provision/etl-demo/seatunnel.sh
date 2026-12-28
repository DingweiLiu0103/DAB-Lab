#!/bin/bash
# DolphinScheduler runs this task with -c <generated file> and -i name=value.
set -eu
export JAVA_HOME=/opt/st-java
export PATH="$JAVA_HOME/bin:$PATH"
export JAVA_OPTS="-XX:ActiveProcessorCount=2 -Djava.net.preferIPv4Stack=true"
exec /opt/seatunnel/bin/seatunnel.sh -m local "$@"

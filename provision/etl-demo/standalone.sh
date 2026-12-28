#!/bin/bash
set -eu
# Only initialize the bundled H2 schema once. The upstream schema drops existing tables.
export SPRING_DATASOURCE_URL='jdbc:h2:file:/state/demo;MODE=MySQL;DB_CLOSE_DELAY=-1;DATABASE_TO_LOWER=true'
export SPRING_SQL_INIT_MODE=always
if [ -s /state/demo.mv.db ]; then
    export SPRING_SQL_INIT_MODE=never
fi
export JAVA_OPTS="-Xms128m -Xmx768m -XX:ActiveProcessorCount=2 -Djava.net.preferIPv4Stack=true"
exec /bin/bash /opt/dolphinscheduler/standalone-server/bin/start.sh

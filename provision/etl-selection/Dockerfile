# Supply the isolated SeaTunnel 3.1.0 image built from provision/etl-demo.
ARG DATAFORGE_DOLPHIN_IMAGE=dataforge-phase-74-dolphin:latest
FROM ${DATAFORGE_DOLPHIN_IMAGE} AS runtime
FROM eclipse-temurin:17-jdk-jammy@sha256:163b4478e9f04b27dfa6e0c598fe27727b7bf79b75acd2638cff9d264c258735 AS build
COPY --from=runtime /opt/seatunnel/ /opt/seatunnel/
WORKDIR /build
COPY *.java ./
RUN test -r /opt/seatunnel/lib/postgresql-42.7.10.jar && \
    mkdir -p classes/META-INF/services && \
    javac -encoding UTF-8 -proc:none -cp '/opt/seatunnel/starter/seatunnel-starter.jar:/opt/seatunnel/connectors/*:/opt/seatunnel/lib/*' -d classes *.java && \
    cd classes && printf '%s\n' dab.selection.SelectionFactory > META-INF/services/org.apache.seatunnel.api.table.factory.Factory && \
    jar xf /opt/seatunnel/connectors/connector-fake-3.1.0.jar org/apache/seatunnel/connectors/seatunnel/common/source META-INF/LICENSE META-INF/NOTICE && \
    jar cf /build/connector-dab-selection-1.jar .

FROM runtime
USER root
COPY --from=build /build/connector-dab-selection-1.jar /opt/seatunnel/connectors/
RUN printf '\nseatunnel.source.DabSelection = connector-dab-selection\n' >> /opt/seatunnel/connectors/plugin-mapping.properties
USER 10001:10001

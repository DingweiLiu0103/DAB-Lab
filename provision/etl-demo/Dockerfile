# Keep this demo entirely separate from the regular web and trainer images.
FROM postgres:17-alpine@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325 AS source
COPY --chmod=755 orders.sh /docker-entrypoint-initdb.d/10-orders.sh

FROM python:3.12-slim AS bootstrap
RUN install -d -m 0700 -o 10001 -g 10001 /binding
COPY bootstrap.py orders.conf amount.conf /demo/
USER 10001:10001
ENTRYPOINT ["python", "-I", "/demo/bootstrap.py"]

FROM eclipse-temurin:17-jre-jammy@sha256:5a08413e590b6e5a47435cd77447bd965c76317a627dcc9b8239a43db5bde096 AS java17

FROM python:3.12-slim AS distribution
RUN --mount=type=cache,target=/dist python -u - <<'PY'
import hashlib, pathlib, shutil, subprocess, urllib.request
name = 'apache-seatunnel-3.1.0-bin.tar.gz'
expected = 'd063b63add81c32cf15221acfbee77e2eeb0bd60dcdf7ff4b034ee1c624ebd36'
archive = pathlib.Path('/dist', name)
def verified():
    if not archive.exists():
        return False
    with archive.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == expected
for host in ('downloads.apache.org', 'archive.apache.org/dist'):
    if verified():
        break
    print('Fetching', name, 'from', host)
    try:
        with urllib.request.urlopen(f'https://{host}/seatunnel/3.1.0/{name}', timeout=60) as reply, archive.open('wb') as out:
            shutil.copyfileobj(reply, out, 1024 * 1024)
    except OSError as error:
        print(error)
if not verified():
    raise RuntimeError('SeaTunnel download failed or SHA-256 mismatch')
pathlib.Path('/st').mkdir()
subprocess.run(['tar', '-xzf', archive, '-C', '/st', '--strip-components=1'], check=True)
PY
ADD --checksum=sha256:265371b01e887077ad3a4717c269a445b23ae6fd4ae575d39afb8e845ed889b2 https://repo.maven.apache.org/maven2/org/apache/seatunnel/connector-file-local/3.1.0/connector-file-local-3.1.0.jar /st/connectors/
ADD --checksum=sha256:ad8ad6d5a8bd1eb77e414e38e87596399fde7d1a08cf8d28b85730d7f1406653 https://repo.maven.apache.org/maven2/org/apache/seatunnel/connector-jdbc/3.1.0/connector-jdbc-3.1.0.jar /st/connectors/
ADD --checksum=sha256:cab1cd67cfa25c25de4348e532298028288a877ba01c77d1619fe45416193387 https://repo.maven.apache.org/maven2/org/postgresql/postgresql/42.7.10/postgresql-42.7.10.jar /st/lib/
RUN chmod -R a+rX /st && chmod a+x /st/bin/*.sh

FROM apache/dolphinscheduler-standalone-server:3.4.3@sha256:34ce695512b072f25fc44273ae8b644fc0089c50554e8db6643a2600f673cc7e AS dolphin
# The SeaTunnel plugin uses pstree to stop the complete child process tree.
RUN sed -i 's|http://|https://|g' /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends psmisc \
    && rm -rf /var/lib/apt/lists/* && command -v pstree
COPY --from=java17 /opt/java/openjdk/ /opt/st-java/
COPY --from=distribution /st/ /opt/seatunnel/
COPY --chmod=755 seatunnel.sh /opt/local/bin/seatunnel.sh
COPY --chmod=755 standalone.sh /opt/local/standalone.sh
RUN groupadd --gid 10001 demo && useradd --uid 10001 --gid demo --create-home demo \
    && install -d -o demo -g demo /exchange /state /opt/seatunnel/logs /opt/dolphinscheduler/logs \
    && sed -i 's/^sudo.enable=true/sudo.enable=false/' standalone-server/conf/common.properties \
    && sed -i 's|^$JAVA_HOME/bin/java |exec $JAVA_HOME/bin/java |' standalone-server/bin/start.sh \
    && printf '\nexport SEATUNNEL_HOME=/opt/local\n' >> standalone-server/conf/dolphinscheduler_env.sh
USER 10001:10001
ENV HOME=/home/demo
CMD ["/opt/local/standalone.sh"]

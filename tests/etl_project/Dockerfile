FROM dataforge-web-tests:local AS web
FROM dataforge-trainer-tests:cpu
USER root
COPY --from=web /usr/local/lib/python3.12/site-packages/ /opt/webdeps/
RUN echo '/opt/webdeps' > /usr/local/lib/python3.12/site-packages/dab-tests.pth
COPY --from=web /opt/dataforge/ /opt/dataforge/
USER 10001:10001

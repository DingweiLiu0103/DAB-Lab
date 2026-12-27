FROM python:3.12-slim
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install --no-install-recommends -y openssh-server && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* && useradd -m -s /bin/bash lab && passwd -d lab
COPY ops/target.sh /target.sh
CMD ["/bin/sh","/target.sh"]

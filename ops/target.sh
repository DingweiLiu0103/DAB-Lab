#!/bin/sh
# Disposable single-user test fixture. No published SSH port or host mounts.
set -eu
umask 077
mkdir -p /run/sshd
if [ ! -e /keys/id ]; then
  ssh-keygen -q -t ed25519 -N '' -f /keys/id
fi
if [ ! -e /etc/ssh/ssh_host_ed25519_key ]; then
  ssh-keygen -q -t ed25519 -N '' -f /etc/ssh/ssh_host_ed25519_key
fi
echo "target $(cat /etc/ssh/ssh_host_ed25519_key.pub)" >/keys/known_hosts
install -m 0644 /keys/id.pub /etc/ssh/lab.pub
su -s /bin/sh lab -c 'mkdir -p ~/work && (set -C; echo "Training sandbox" >~/work/README.txt) || true'
chown 10001:10001 /keys/id /keys/known_hosts
if [ "${OPS_SFTP_ONLY:-0}" = 1 ]; then
  set -- -o ForceCommand=internal-sftp
fi
exec /usr/sbin/sshd "$@" -D -e -f /dev/null -h /etc/ssh/ssh_host_ed25519_key -o PasswordAuthentication=no -o KbdInteractiveAuthentication=no -o PermitRootLogin=no -o AllowUsers=lab -o AuthenticationMethods=publickey -o PermitEmptyPasswords=no -o AuthorizedKeysFile=/etc/ssh/lab.pub -o DisableForwarding=yes -o 'Subsystem=sftp internal-sftp'

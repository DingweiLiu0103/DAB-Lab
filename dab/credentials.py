"""Local application key for non-Windows installations. Stored apart from SQLite in Compose."""

import os
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

_PREFIX = 'fernet:v1:'
_LOCK = threading.Lock()


def protect(text, decrypt, directory):
    if decrypt and not text.startswith(_PREFIX):
        raise ValueError('此凭据来自其他系统，请在模型连接中重新配置密钥。')
    try:
        with _LOCK:
            path = Path(directory) / 'models.key'
            if not decrypt and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                # Never overwrite a key when two processes bootstrap the same volume.
                try:
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    pass
                else:
                    with os.fdopen(fd, 'wb') as output:
                        output.write(Fernet.generate_key())
                        output.flush()
                        os.fsync(output.fileno())
            vault = Fernet(path.read_bytes())
        if decrypt:
            return vault.decrypt(text[len(_PREFIX) :].encode('ascii')).decode('utf-8')
        return _PREFIX + vault.encrypt(text.encode('utf-8')).decode('ascii')
    except (OSError, ValueError, InvalidToken) as exc:
        raise ValueError('连接密钥不可用，请检查密钥卷或重新配置模型连接。') from exc

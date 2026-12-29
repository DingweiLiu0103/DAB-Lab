"""Serve only the declared browser assets, with no generated files on disk."""

import json
import mimetypes

from dataforge.paths import STATIC

PUBLIC = {
    "/i18n.js": "i18n.js",
    "/app.js": "app.js",
    "/dsh-chat.js": "dsh-chat.js",
    "/dsh-LICENSES.txt": "dsh-LICENSES.txt",
    "/reports.js": "reports.js",
    "/login.js": "login.js",
    "/retry.js": "retry.js",
    "/style.css": "style.css",
    "/logo.png": "logo.png",
}


def read_asset(name):
    """Keep the public URLs stable and pick up edits on the next refresh."""
    if name == "logo.png":
        return (STATIC / name).read_bytes(), "image/png"
    mime = mimetypes.guess_type(name)[0] or "text/plain"
    if name in ("i18n.js", "app.js", "reports.js", "style.css"):
        bundles = json.loads((STATIC / "bundles.json").read_bytes())
        separator = b"\n;\n" if name.endswith(".js") else b"\n"
        content = separator.join((STATIC / path).read_bytes() for path in bundles[name])
    else:
        content = (STATIC / name).read_bytes()
    return content, mime + "; charset=utf-8"

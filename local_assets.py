"""Prepare the front page from its existing, ordered list of styles and deferred scripts."""
import gzip
import hashlib
import re


def page_assets(web, html):
    assets = {}
    for ext, mime, pattern, tag in (
        ("css", "text/css", r'<link rel="stylesheet" href="/([\w.-]+\.css)\?v=[^"]+">',
         '<link rel="stylesheet" href="{}">'),
        ("js", "text/javascript", r'<script src="/([\w.-]+\.js)\?v=[^"]+" defer></script>',
         '<script src="{}" defer></script>'),
    ):
        matches = list(re.finditer(pattern, html))
        files = [(web / match[1]).read_bytes() for match in matches]
        # A semicolon separates classic scripts even if one ends without a terminator.
        body = b"\n".join(files) if ext == "css" else b'"use strict";\n' + b"\n;\n".join(files)
        path = "/archive." + ext
        version = hashlib.sha256(body).hexdigest()[:16]
        assets[path] = (mime, body, gzip.compress(body, compresslevel=2, mtime=0))
        link = tag.format(f"{path}?v={version}")
        html = re.sub(pattern, lambda m: link if m.start() == matches[0].start() else "", html)
    body = html.encode("utf-8")
    assets["/"] = assets["/index.html"] = ("text/html", body, gzip.compress(body, compresslevel=2, mtime=0))
    return assets

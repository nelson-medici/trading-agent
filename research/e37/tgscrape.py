"""Lectura de la vista web pública de Telegram (t.me/s/<canal>), sin login. Solo lectura."""
from __future__ import annotations

import hashlib
import html
import re
import urllib.request
from html.parser import HTMLParser

UA = "Mozilla/5.0 (X11; Linux x86_64) research-e37-reader"


class _MsgParser(HTMLParser):
    """Extrae id, fecha, texto y marca de edición de cada mensaje de la página."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.msgs: list[dict] = []
        self.cur: dict | None = None
        self.depth = 0            # profundidad dentro del div del mensaje
        self.text_depth = None    # profundidad donde empezó el div de texto
        self.meta_depth = None
        self.buf: list[str] = []
        self.meta_buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "div" and "tgme_widget_message " in cls + " " and a.get("data-post") and "js-widget_message" in cls:
            self._flush()
            self.cur = {"post": a["data-post"], "posted_at": None, "edited": False}
            self.depth = 0
            self.buf, self.meta_buf = [], []
            self.text_depth = self.meta_depth = None
        if self.cur is None:
            return
        if tag == "div":
            self.depth += 1
            if "tgme_widget_message_text" in cls and "reply" not in cls and self.text_depth is None:
                self.text_depth = self.depth
        if tag == "span" and "tgme_widget_message_meta" in cls:
            self.meta_depth = 1
        elif tag == "span" and self.meta_depth:
            self.meta_depth += 1
        if tag == "br" and self.text_depth is not None:
            self.buf.append("\n")
        if tag == "time" and a.get("datetime") and self.cur["posted_at"] is None:
            self.cur["posted_at"] = a["datetime"]

    def handle_endtag(self, tag):
        if self.cur is None:
            return
        if tag == "div":
            if self.text_depth is not None and self.depth == self.text_depth:
                self.text_depth = -1  # texto cerrado
            self.depth -= 1
            if self.depth <= 0:
                self._flush()
        if tag == "span" and self.meta_depth:
            self.meta_depth -= 1

    def handle_data(self, data):
        if self.cur is None:
            return
        if self.text_depth is not None and self.text_depth > 0:
            self.buf.append(data)
        if self.meta_depth:
            self.meta_buf.append(data)

    def _flush(self):
        if self.cur is None:
            return
        txt = "".join(self.buf)
        txt = re.sub(r"[ \t\r\f\v]+", " ", txt)
        txt = re.sub(r" *\n *", "\n", txt).strip()
        self.cur["text"] = txt
        self.cur["edited"] = "edited" in " ".join(self.meta_buf).lower()
        ch, _, mid = self.cur["post"].partition("/")
        self.cur["channel"] = ch
        self.cur["id"] = int(mid) if mid.isdigit() else None
        del self.cur["post"]
        if self.cur["id"] is not None:
            self.msgs.append(self.cur)
        self.cur = None
        self.text_depth = self.meta_depth = None


def parse_page(page_html: str) -> list[dict]:
    p = _MsgParser()
    p.feed(page_html)
    p._flush()
    # una sola fila por id (los álbumes repiten)
    seen, out = set(), []
    for m in p.msgs:
        if m["id"] in seen:
            continue
        seen.add(m["id"])
        out.append(m)
    return sorted(out, key=lambda m: m["id"])


def fetch(handle: str, before: int | None = None, timeout: int = 30) -> str:
    url = f"https://t.me/s/{handle}" + (f"?before={before}" if before else "")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def unescape(s: str) -> str:
    return html.unescape(s)

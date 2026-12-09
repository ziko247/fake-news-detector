"""Lecture bornée d’une publication HTML du HCP référencée dans une actualité."""

import re
from contextlib import closing
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit


HCP_HOSTS = {"www.hcp.ma", "hcp.ma"}


def is_hcp_url(url):
    try:
        target = urlsplit(url)
    except ValueError:
        return False
    return (
        target.scheme == "https"
        and target.netloc.lower() in HCP_HOSTS
        and re.fullmatch(r"/[^\s]+\.html", target.path) is not None
    )


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag == "p":
            self.current = []
        elif tag == "br" and self.current is not None:
            self.current.append("\n\n")

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == "p" and self.current is not None:
            self.items.append("".join(self.current))
            self.current = None


def read_publication(url):
    if not is_hcp_url(url):
        return ""
    target = urlsplit(url)
    try:
        with closing(HTTPSConnection(target.netloc, timeout=4)) as connection:
            connection.request("GET", target.path)
            with connection.getresponse() as response:
                if response.status != 200 or "text/html" not in response.getheader("Content-Type", ""):
                    return ""
                body = response.read(512_001)
                if len(body) > 512_000:
                    return ""
                encoding = response.headers.get_content_charset() or "utf-8"
        parser = Paragraphs()
        parser.feed(body.decode(encoding, errors="replace"))
    except (OSError, HTTPException, LookupError, ValueError):
        return ""
    return "\n\n".join(parser.items)

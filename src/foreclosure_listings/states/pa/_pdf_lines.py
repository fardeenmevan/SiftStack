"""PDF text for the Pennsylvania county sheriffs that publish a list as a PDF (pdfminer.six).

``states.il._pdf.rows`` groups whole text fragments by y position, which is right for a
table PDF but not for a PDF whose body is ONE giant text run (Bucks County's list extracts as
a single line per page, with the space at every soft line break lost: "RIDGELANE"). This module
rebuilds lines from the individual CHARACTERS: grouped by y, ordered by x, with a space
inserted wherever the gap between two glyphs is wide enough to be one. No-break spaces and soft
hyphens (which Bucks uses inside parcel numbers) are normalized.
"""

import io


def _chars(obj, out):
    from pdfminer.layout import LTChar

    if isinstance(obj, LTChar):
        out.append(obj)
    elif hasattr(obj, "__iter__"):
        for child in obj:
            _chars(child, out)


def lines(data: bytes, tolerance: float = 2.0) -> list:
    """One string per visual line, reading order, page breaks marked by a "\\f" line."""
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams

    result = []
    for page in extract_pages(io.BytesIO(data), laparams=LAParams()):
        chars = []
        _chars(page, chars)
        chars.sort(key=lambda c: (-round(c.y0), c.x0))
        groups, line, last_y = [], [], None
        for c in chars:
            y = round(c.y0)
            if last_y is not None and abs(y - last_y) > tolerance:
                groups.append(line)
                line = []
            last_y = y
            line.append(c)
        if line:
            groups.append(line)
        for group in groups:
            group.sort(key=lambda c: c.x0)
            text, prev_x = "", None
            for c in group:
                if prev_x is not None and c.x0 - prev_x > c.size * 0.18:
                    text += " "
                text += c.get_text()
                prev_x = c.x1
            text = text.replace("\xa0", " ").replace("\xad", "-")
            text = " ".join(text.split())
            if text:
                result.append(text)
        result.append("\f")
    return result


def joined(data: bytes) -> str:
    """All lines as one whitespace-normalized string (page-break markers dropped)."""
    return " ".join(" ".join(l for l in lines(data) if l != "\f").split())


def has_text_layer(data: bytes) -> bool:
    """False for a scanned image PDF, which carries no characters at all."""
    return any(l != "\f" for l in lines(data))


def link(page_url: str, href: str) -> str:
    from urllib.parse import urljoin

    return urljoin(page_url, href.replace(" ", "%20"))


def get_pdf(ctx, key, url, seq, **kw):
    """One GET of a PDF, marked as a result page so parse() finds it."""
    doc = ctx.http.get(key, url, seq=seq, kind="pdf", **kw)
    doc.request["result_page"] = 1
    return doc


def base_of(soup, page_url: str) -> str:
    """The page's <base href> when it has one (the Revize CMS sites resolve every relative link
    against it, not against the page URL), else the page URL."""
    tag = soup.find("base", href=True)
    return tag["href"] if tag else page_url

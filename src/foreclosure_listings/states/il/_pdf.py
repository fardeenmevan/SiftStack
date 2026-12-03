"""PDF text for the Illinois sheriffs that publish a list as a PDF (pdfminer.six, already a dependency)."""

import io


def text(data: bytes) -> str:
    """Reading-order text, one logical line per row of the source layout."""
    from pdfminer.high_level import extract_text
    from pdfminer.layout import LAParams

    return extract_text(io.BytesIO(data), laparams=LAParams(line_margin=0.1, boxes_flow=None))


def rows(data: bytes, tolerance: float = 3.0) -> list:
    """Text lines grouped by vertical position, left to right, as one string per table row.

    A table PDF extracted in reading order comes out one COLUMN at a time; grouping the
    text fragments by their y coordinate puts a row's cells back together.
    """
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextContainer, LTTextLine

    out = []
    for page_no, page in enumerate(extract_pages(io.BytesIO(data), laparams=LAParams(boxes_flow=None))):
        frags = []

        def walk(obj):
            if isinstance(obj, LTTextLine):
                t = obj.get_text().strip()
                if t:
                    frags.append((obj.y0, obj.x0, t))
            elif isinstance(obj, LTTextContainer) or hasattr(obj, "__iter__"):
                for c in obj:
                    walk(c)

        walk(page)
        frags.sort(key=lambda f: (-f[0], f[1]))
        line, last_y = [], None
        for y, x, t in frags:
            if last_y is not None and abs(y - last_y) > tolerance:
                out.append(" ".join(s for _x, s in sorted(line)))
                line = []
            if not line:
                last_y = y
            line.append((x, t))
        if line:
            out.append(" ".join(s for _x, s in sorted(line)))
    return out

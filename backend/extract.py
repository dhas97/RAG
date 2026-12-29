"""Run parsers in a disposable process with a wall deadline imposed by the worker."""

import io, json, sys, re


def split(data, pdf):
    if pdf:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as doc:
            if len(doc.pages) > 500:
                raise ValueError
            pages = [p.extract_text() or "" for p in doc.pages]
    else:
        pages = [data.decode("utf-8-sig")]
    if sum(map(len, pages)) > 2000000:
        raise ValueError
    chunks = []
    for page, text in enumerate(pages, 1):
        sentences = [
            s[i : i + 300]
            for s in re.split(r"(?<=[.!?])\s+|\n+", text.strip())
            for i in range(0, len(s), 300)
        ]
        for i in range(0, len(sentences), 3):
            if len(chunks) >= 3000:
                raise ValueError
            chunks.append(
                dict(
                    text=" ".join(sentences[i : i + 5]),
                    parent_text=" ".join(sentences[max(0, i - 2) : i + 7]),
                    page_number=page if pdf else None,
                )
            )
            if i + 5 >= len(sentences):
                break
    if not chunks:
        raise ValueError
    return chunks


if __name__ == "__main__":
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2,) * 2)
    print(json.dumps(split(sys.stdin.buffer.read(), sys.argv[1] == "pdf")))

import pypdfium2 as pdfium

from .base import MAX_TEXT_CHARS, Extracted


class PdfExtractor:
    name = "pdf"
    version = 1
    extensions = frozenset({".pdf"})

    def extract(self, data: bytes) -> Extracted:
        document = pdfium.PdfDocument(data)
        try:
            title = document.get_metadata_dict().get("Title", "")
            pages, length = [], 0
            for index in range(len(document)):
                page = document[index]
                textpage = page.get_textpage()
                text = textpage.get_text_bounded()
                textpage.close()
                page.close()
                pages.append(text)
                length += len(text)
                if length >= MAX_TEXT_CHARS:
                    break
            return Extracted(title=title, text="\n".join(pages))
        finally:
            document.close()

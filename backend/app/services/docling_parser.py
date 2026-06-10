import logging
import time
from pathlib import Path

from pydantic import BaseModel, Field

from app.services.langfuse_monitor import langfuse_monitor

logger = logging.getLogger(__name__)


class DoclingParseError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ExtractedImage(BaseModel):
    page_number: int
    image_index: int
    local_path: str
    width: int
    height: int


class ParseResult(BaseModel):
    page_count: int
    markdown: str
    images: list[ExtractedImage]
    page_texts: dict[int, str] = Field(default_factory=dict)


class DoclingParser:
    def __init__(self) -> None:
        self._converter = None

    def _get_converter(self):
        if self._converter is None:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import DocumentConverter, PdfFormatOption

            pipeline = PdfPipelineOptions()
            pipeline.generate_picture_images = True
            pipeline.generate_page_images = False
            self._converter = DocumentConverter(
                format_options={
                    InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline)
                }
            )
        return self._converter

    def parse(self, pdf_path: Path) -> ParseResult:
        from docling.datamodel.base_models import ConversionStatus
        from docling_core.types.doc import ImageRefMode, PictureItem

        converter = self._get_converter()
        start = time.monotonic()
        try:
            result = converter.convert(source=pdf_path, raises_on_error=False)
        except Exception as exc:
            latency_ms = (time.monotonic() - start) * 1000
            try:
                langfuse_monitor.trace_parsing(
                    pdf_path=str(pdf_path),
                    latency_ms=latency_ms,
                    error=str(exc),
                )
            except Exception:
                logger.warning("Langfuse parsing trace failed", exc_info=True)
            raise DoclingParseError(f"Docling convert failed: {exc}") from exc
        if result.status != ConversionStatus.SUCCESS:
            latency_ms = (time.monotonic() - start) * 1000
            try:
                langfuse_monitor.trace_parsing(
                    pdf_path=str(pdf_path),
                    latency_ms=latency_ms,
                    error=f"Docling conversion status: {result.status}",
                )
            except Exception:
                logger.warning("Langfuse parsing trace failed", exc_info=True)
            raise DoclingParseError(f"Docling conversion status: {result.status}")
        markdown = result.document.export_to_markdown(
            image_mode=ImageRefMode.PLACEHOLDER
        )
        images: list[ExtractedImage] = []
        out_dir = pdf_path.parent / "images"
        out_dir.mkdir(parents=True, exist_ok=True)
        for i, picture in enumerate(result.document.pictures):
            if not isinstance(picture, PictureItem):
                continue
            if not picture.prov:
                continue
            page_no = picture.prov[0].page_no
            pil_image = picture.get_image(result.document)
            if pil_image is None:
                continue
            local = out_dir / f"page_{page_no}_{i}.png"
            pil_image.save(str(local), format="PNG")
            images.append(
                ExtractedImage(
                    page_number=page_no,
                    image_index=i,
                    local_path=str(local),
                    width=pil_image.width,
                    height=pil_image.height,
                )
            )
        page_texts: dict[int, str] = {}
        for page_no, page in result.document.pages.items():
            page_texts[page_no] = page.export_to_markdown(
                image_mode=ImageRefMode.PLACEHOLDER
            )
        latency_ms = (time.monotonic() - start) * 1000
        try:
            langfuse_monitor.trace_parsing(
                pdf_path=str(pdf_path),
                page_count=len(result.document.pages),
                image_count=len(images),
                latency_ms=latency_ms,
            )
        except Exception:
            logger.warning("Langfuse parsing trace failed", exc_info=True)
        return ParseResult(
            page_count=len(result.document.pages),
            markdown=markdown,
            images=images,
            page_texts=page_texts,
        )


docling_parser = DoclingParser()

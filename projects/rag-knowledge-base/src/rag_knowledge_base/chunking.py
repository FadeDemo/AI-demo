import json
import re
from dataclasses import dataclass

from rag_knowledge_base.document import Document


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    document_version: str
    title: str
    source: str
    start: int
    end: int
    text: str
    section: tuple[str, ...] = ()
    has_partial_code_block: bool = False


def _validate_non_negative_int(value: object) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"Expected an integer, got {type(value)}")
    if value < 0:
        raise ValueError(f"Expected a non-negative integer, got {value}")


def _validate_chunk_size(chunk_size: int) -> None:
    _validate_non_negative_int(chunk_size)
    if chunk_size == 0:
        raise ValueError("Chunk size must be positive")


def _validate_zero_overlap(overlap: object, strategy: str) -> None:
    _validate_non_negative_int(overlap)
    if overlap != 0:
        raise ValueError(f"Overlap must be zero for {strategy}")


def split_text(text: str, chunk_size: int, overlap: int) -> list[tuple[int, int, str]]:
    _validate_chunk_size(chunk_size)
    _validate_non_negative_int(overlap)
    if overlap >= chunk_size:
        raise ValueError(
            f"Overlap must be less than chunk size, got {overlap} >= {chunk_size}"
        )
    if not text:
        return []
    result = []
    for i in range(0, len(text), chunk_size - overlap):
        start = i
        end = min(i + chunk_size, len(text))
        chunk = text[start:end]
        result.append((start, end, chunk))
        if end == len(text):
            break
    return result


def chunk_document(
    document: Document,
    document_version: str,
    chunk_size: int,
    overlap: int = 0,
    *,
    strategy: str = "fixed",
) -> list[Chunk]:
    chunks = []
    is_markdown = document.source.lower().endswith(".md")
    sections = find_section_starts(document.text) if is_markdown else []
    code_block_ranges = find_code_block_ranges(document.text) if is_markdown else []
    if strategy == "fixed":
        splited_text = split_text(document.text, chunk_size, overlap)
    elif strategy == "heading_and_paragraph":
        _validate_zero_overlap(overlap, strategy)
        splited_text = split_by_heading_and_paragraph(
            document.text, sections, chunk_size, is_markdown=is_markdown
        )
    elif strategy == "recursive":
        _validate_zero_overlap(overlap, strategy)
        splited_text = split_recursively(
            document.text, chunk_size, is_markdown=is_markdown
        )
    else:
        raise ValueError(f"Invalid strategy: {strategy}")
    section_index: int = 0
    current_section: tuple[str, ...] = ()
    for start, end, text in splited_text:
        while section_index < len(sections) and sections[section_index][0] <= start:
            current_section = sections[section_index][1]
            section_index += 1
        chunk_id = {
            "doc_id": document.doc_id,
            "document_version": document_version,
            "chunk_size": chunk_size,
            "overlap": overlap,
            "start": start,
            "end": end,
            "strategy": strategy,
        }
        chunk = Chunk(
            chunk_id=json.dumps(chunk_id),
            doc_id=document.doc_id,
            document_version=document_version,
            title=document.title,
            source=document.source,
            start=start,
            end=end,
            text=text,
            section=current_section,
            has_partial_code_block=contains_partial_code_block(
                start, end, code_block_ranges
            ),
        )
        chunks.append(chunk)
    return chunks


def prepare_chunks(
    documents: list[Document],
    document_version: str,
    chunk_size: int,
    overlap: int = 0,
    *,
    strategy: str = "fixed",
) -> list[Chunk]:
    chunks = []
    for document in documents:
        chunks.extend(
            chunk_document(
                document, document_version, chunk_size, overlap, strategy=strategy
            )
        )
    return chunks


def find_section_starts(
    text: str,
) -> list[tuple[int, tuple[str, ...]]]:
    offset: int = 0
    in_code_block: bool = False
    heading_stack: list[tuple[int, str]] = []
    sections: list[tuple[int, tuple[str, ...]]] = []
    for line in text.splitlines(keepends=True):
        if line.startswith("```"):
            in_code_block = not in_code_block
        if not in_code_block and (match := re.match(r"^(#{1,6}) (.+)", line)):
            while heading_stack and heading_stack[-1][0] >= len(match.group(1)):
                heading_stack.pop()
            heading_stack.append((len(match.group(1)), match.group(2)))
            path = tuple(title for _, title in heading_stack)
            sections.append((offset, path))
        offset += len(line)
    return sections


def find_code_block_ranges(
    text: str,
) -> list[tuple[int, int]]:
    offset: int = 0
    code_block_start: int | None = None
    ranges: list[tuple[int, int]] = []
    for line in text.splitlines(keepends=True):
        if line.startswith("```"):
            if code_block_start is None:
                code_block_start = offset
            else:
                ranges.append((code_block_start, offset + len(line)))
                code_block_start = None
        offset += len(line)
    return ranges


def contains_partial_code_block(
    start: int,
    end: int,
    code_block_ranges: list[tuple[int, int]],
) -> bool:
    for code_block_start, code_block_end in code_block_ranges:
        if end <= code_block_start or start >= code_block_end:
            continue
        if start <= code_block_start and end >= code_block_end:
            continue
        return True
    return False


def build_section_ranges(
    text_length: int,
    sections: list[tuple[int, tuple[str, ...]]],
) -> list[tuple[int, int]]:
    start: int = 0
    ranges: list[tuple[int, int]] = []
    for section_start, _ in sections:
        if section_start > start:
            ranges.append((start, section_start))
        start = section_start
    if start < text_length:
        ranges.append((start, text_length))
    return ranges


def build_paragraph_ranges(
    text: str,
    section_start: int,
    section_end: int,
    *,
    is_markdown: bool,
    separate_headings: bool = True,
) -> list[tuple[int, int]]:
    """按标题行、正文段落和代码块划分章节，保留它们在原文中的位置。"""
    ranges: list[tuple[int, int]] = []
    paragraph_start = section_start
    offset = section_start
    in_code_block = False
    pending_break = False

    for line in text[section_start:section_end].splitlines(keepends=True):
        line_start = offset
        offset += len(line)

        is_code_marker = is_markdown and line.startswith("```")
        if in_code_block:
            if is_code_marker:
                in_code_block = False
                pending_break = True
            continue

        # 等下一行非空内容出现再结束上一段，让分隔空行留在上一段末尾。
        if not line.strip():
            pending_break = True
            continue

        is_heading = is_markdown and re.match(r"^#{1,6} .+", line) is not None
        should_separate_heading = is_heading and separate_headings
        starts_paragraph = pending_break or should_separate_heading or is_code_marker
        if starts_paragraph and paragraph_start < line_start:
            ranges.append((paragraph_start, line_start))
            paragraph_start = line_start

        in_code_block = is_code_marker
        pending_break = should_separate_heading

    if paragraph_start < section_end:
        ranges.append((paragraph_start, section_end))
    return ranges


def merge_paragraph_ranges(
    paragraph_ranges: list[tuple[int, int]],
    chunk_size: int,
) -> list[tuple[int, int]]:
    merged_ranges: list[tuple[int, int]] = []
    if paragraph_ranges:
        chunk_start, chunk_end = paragraph_ranges[0]
        for start, end in paragraph_ranges[1:]:
            if chunk_end == start and end - chunk_start <= chunk_size:
                chunk_end = end
            else:
                merged_ranges.append((chunk_start, chunk_end))
                chunk_start, chunk_end = start, end
        merged_ranges.append((chunk_start, chunk_end))
    return merged_ranges


def split_oversized_ranges(
    text: str,
    paragraph_ranges: list[tuple[int, int]],
    chunk_size: int,
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []

    for start, end in paragraph_ranges:
        if end - start > chunk_size:
            for split_start, split_end, _ in split_text(text[start:end], chunk_size, 0):
                ranges.append((start + split_start, start + split_end))
        else:
            ranges.append((start, end))
    return ranges


def split_by_heading_and_paragraph(
    text: str,
    sections: list[tuple[int, tuple[str, ...]]],
    chunk_size: int,
    *,
    is_markdown: bool,
) -> list[tuple[int, int, str]]:
    _validate_chunk_size(chunk_size)
    section_ranges = build_section_ranges(len(text), sections)
    result: list[tuple[int, int, str]] = []
    for section_start, section_end in section_ranges:
        paragraph_ranges = build_paragraph_ranges(
            text, section_start, section_end, is_markdown=is_markdown
        )
        undersized_ranges = split_oversized_ranges(text, paragraph_ranges, chunk_size)
        merged_ranges = merge_paragraph_ranges(undersized_ranges, chunk_size)
        for start, end in merged_ranges:
            result.append((start, end, text[start:end]))
    return result


def build_sentence_ranges(
    text: str,
    paragraph_start: int,
    paragraph_end: int,
) -> list[tuple[int, int]]:
    sentence_endings = "。！？"
    ranges: list[tuple[int, int]] = []
    sentence_start = paragraph_start
    pending_break = False
    for offset in range(paragraph_start, paragraph_end):
        char = text[offset]
        if char in sentence_endings:
            pending_break = True
            continue
        if char.isspace():
            continue
        if pending_break:
            ranges.append((sentence_start, offset))
            sentence_start = offset
            pending_break = False
    if sentence_start < paragraph_end:
        ranges.append((sentence_start, paragraph_end))
    return ranges


def split_oversized_paragraphs_by_sentence(
    text: str,
    paragraph_ranges: list[tuple[int, int]],
    chunk_size: int,
    *,
    is_markdown: bool,
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for start, end in paragraph_ranges:
        if end - start > chunk_size:
            is_code_block = is_markdown and text.startswith("```", start, end)
            if is_code_block:
                ranges.append((start, end))
            else:
                sentence_ranges = build_sentence_ranges(text, start, end)
                ranges.extend(sentence_ranges)
        else:
            ranges.append((start, end))
    return ranges


def split_recursively(
    text: str,
    chunk_size: int,
    *,
    is_markdown: bool,
) -> list[tuple[int, int, str]]:
    _validate_chunk_size(chunk_size)
    result: list[tuple[int, int, str]] = []
    paragraph_ranges = build_paragraph_ranges(
        text, 0, len(text), is_markdown=is_markdown, separate_headings=False
    )
    sentence_ranges = split_oversized_paragraphs_by_sentence(
        text, paragraph_ranges, chunk_size, is_markdown=is_markdown
    )
    undersized_ranges = split_oversized_ranges(text, sentence_ranges, chunk_size)
    merged_ranges = merge_paragraph_ranges(undersized_ranges, chunk_size)
    for start, end in merged_ranges:
        result.append((start, end, text[start:end]))
    return result

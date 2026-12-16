import json
import re
from dataclasses import dataclass
from typing import Any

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


def split_text(text: str, chunk_size: int, overlap: int) -> list[tuple[int, int, str]]:
    def check_int(value: Any) -> None:
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError(f"Expected an integer, got {type(value)}")
        if value < 0:
            raise ValueError(f"Expected a non-negative integer, got {value}")

    check_int(chunk_size)
    if chunk_size == 0:
        raise ValueError("Chunk size must be positive")
    check_int(overlap)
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
    overlap: int,
) -> list[Chunk]:
    chunks = []
    splited_text = split_text(document.text, chunk_size, overlap)
    sections = (
        find_section_starts(document.text)
        if document.source.lower().endswith(".md")
        else []
    )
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
        )
        chunks.append(chunk)
    return chunks


def prepare_chunks(
    documents: list[Document],
    document_version: str,
    chunk_size: int,
    overlap: int,
) -> list[Chunk]:
    chunks = []
    for document in documents:
        chunks.extend(chunk_document(document, document_version, chunk_size, overlap))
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
) -> list[tuple[int, int]]:
    offset: int = section_start
    paragraph_start: int = section_start
    in_code_block: bool = False
    ranges: list[tuple[int, int]] = []
    for line in text[section_start:section_end].splitlines(keepends=True):
        if line.startswith("```"):
            in_code_block = not in_code_block
        if (
            is_markdown
            and not in_code_block
            and (_ := re.match(r"^(#{1,6}) (.+)", line))
        ):
            ranges.append((offset, offset + len(line)))
            paragraph_start = offset + len(line)
            continue

        offset += len(line)

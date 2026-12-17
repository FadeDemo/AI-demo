"""验证固定长度切分、章节和段落的划分以及文档片段记录。"""

import unittest
from dataclasses import replace

from rag_knowledge_base.chunking import (
    Chunk,
    build_paragraph_ranges,
    build_section_ranges,
    chunk_document,
    find_section_starts,
    split_text,
)
from rag_knowledge_base.document import Document


class SplitTextTests(unittest.TestCase):
    def test_course_example_stops_after_covering_the_end(self) -> None:
        self.assertEqual(
            split_text("ABCDEFGHIJKLMN", 6, 2),
            [(0, 6, "ABCDEF"), (4, 10, "EFGHIJ"), (8, 14, "IJKLMN")],
        )

    def test_short_tail_ends_at_the_text_length(self) -> None:
        cases = (
            (0, [(0, 6, "ABCDEF"), (6, 7, "G")]),
            (2, [(0, 6, "ABCDEF"), (4, 7, "EFG")]),
        )
        for overlap, expected in cases:
            with self.subTest(overlap=overlap):
                self.assertEqual(split_text("ABCDEFG", 6, overlap), expected)

    def test_overlap_one_less_than_chunk_size(self) -> None:
        self.assertEqual(
            split_text("ABCDE", 4, 3),
            [(0, 4, "ABCD"), (1, 5, "BCDE")],
        )

    def test_empty_or_single_chunk_text(self) -> None:
        cases = (
            ("", []),
            ("ABCDE", [(0, 5, "ABCDE")]),
            ("ABCDEF", [(0, 6, "ABCDEF")]),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(split_text(text, 6, 2), expected)

    def test_offsets_count_code_points_and_keep_whitespace(self) -> None:
        self.assertEqual(
            split_text("甲🙂 乙丙", 3, 1),
            [(0, 3, "甲🙂 "), (2, 5, " 乙丙")],
        )

    def test_rejects_invalid_parameters_even_for_empty_text(self) -> None:
        cases = (
            (0, 0, ValueError),
            (-1, 0, ValueError),
            (6, -1, ValueError),
            (6, 6, ValueError),
            (6, 7, ValueError),
            (6.0, 0, TypeError),
            (6, 0.5, TypeError),
            (6, False, TypeError),
        )
        for chunk_size, overlap, error in cases:
            with self.subTest(chunk_size=chunk_size, overlap=overlap):
                with self.assertRaises(error):
                    split_text("", chunk_size, overlap)


class FindSectionStartsTests(unittest.TestCase):
    def test_tracks_character_offsets_and_heading_paths(self) -> None:
        text = "# 请求处理\n\n## 等待\n### 超时\n## 重试\n# 日志"

        self.assertEqual(
            find_section_starts(text),
            [
                (0, ("请求处理",)),
                (8, ("请求处理", "等待")),
                (14, ("请求处理", "等待", "超时")),
                (21, ("请求处理", "重试")),
                (27, ("日志",)),
            ],
        )

    def test_ignores_code_comments_and_resumes_after_code_block(self) -> None:
        text = "# 请求处理\n```python\n# 注释\n```\n## 重试"

        self.assertEqual(
            find_section_starts(text),
            [
                (0, ("请求处理",)),
                (text.index("## 重试"), ("请求处理", "重试")),
            ],
        )

    def test_requires_a_space_after_one_to_six_hashes(self) -> None:
        text = "#缺少空格\n####### 超过六级\n###### 细节"

        self.assertEqual(
            find_section_starts(text), [(text.index("###### 细节"), ("细节",))]
        )

    def test_returns_no_sections_for_empty_or_plain_text(self) -> None:
        for text in ("", "普通正文\n\n没有标题。"):
            with self.subTest(text=text):
                self.assertEqual(find_section_starts(text), [])


class BuildSectionRangesTests(unittest.TestCase):
    def test_each_range_ends_at_the_next_heading_or_document_end(self) -> None:
        sections = [
            (0, ("请求处理",)),
            (8, ("请求处理", "等待")),
            (55, ("请求处理", "重试")),
        ]

        self.assertEqual(
            build_section_ranges(107, sections), [(0, 8), (8, 55), (55, 107)]
        )

    def test_preserves_preamble_and_consecutive_headings(self) -> None:
        text = "前言\n# 请求处理\n## 重试\n认证失败立即停止。"

        ranges = build_section_ranges(len(text), find_section_starts(text))

        self.assertEqual(
            [text[start:end] for start, end in ranges],
            ["前言\n", "# 请求处理\n", "## 重试\n认证失败立即停止。"],
        )

    def test_text_without_headings_has_no_empty_ranges(self) -> None:
        self.assertEqual(build_section_ranges(0, []), [])
        self.assertEqual(build_section_ranges(10, []), [(0, 10)])


class BuildParagraphRangesTests(unittest.TestCase):
    def test_course_example_separates_the_heading_and_two_paragraphs(self) -> None:
        text = (
            "## 重试规则\n"
            "只读查询首次尝试失败后，最多再试两次。认证失败立即停止。\n\n"
            "写入资料的操作不按这条规则自动重试。"
        )

        ranges = build_paragraph_ranges(text, 0, len(text), is_markdown=True)

        self.assertEqual(ranges, [(0, 8), (8, 38), (38, 56)])

    def test_uses_document_offsets_and_stops_at_the_section_end(self) -> None:
        text = "前言\n# 等待\n\n第一行。\n第二行。\n\n\n第三行。\n# 重试"
        section_start = text.index("# 等待")
        section_end = text.index("# 重试")

        ranges = build_paragraph_ranges(
            text, section_start, section_end, is_markdown=True
        )

        self.assertEqual(
            [text[start:end] for start, end in ranges],
            ["# 等待\n\n", "第一行。\n第二行。\n\n\n", "第三行。\n"],
        )

    def test_trailing_blank_line_stays_with_the_heading(self) -> None:
        text = "# 请求处理\n\n"

        self.assertEqual(
            build_paragraph_ranges(text, 0, len(text), is_markdown=True), [(0, 8)]
        )

    def test_code_blocks_keep_both_markers_and_internal_blank_lines(self) -> None:
        code = "```python\nx = 1\n\n# 注释\n```\n"
        cases = (
            ["说明\n", code, "结束"],
            ["说明\n\n", code + "\n", "结束"],
            [code, "```\n```"],
        )
        for expected in cases:
            text = "".join(expected)
            with self.subTest(text=text):
                ranges = build_paragraph_ranges(text, 0, len(text), is_markdown=True)
                self.assertEqual([text[start:end] for start, end in ranges], expected)

    def test_plain_text_only_splits_on_blank_lines(self) -> None:
        text = "# 标题\n```python\n甲\n\n乙\n```"

        ranges = build_paragraph_ranges(text, 0, len(text), is_markdown=False)

        self.assertEqual(
            [text[start:end] for start, end in ranges],
            ["# 标题\n```python\n甲\n\n", "乙\n```"],
        )

    def test_empty_section_returns_no_ranges(self) -> None:
        self.assertEqual(build_paragraph_ranges("", 0, 0, is_markdown=True), [])


class ChunkDocumentTests(unittest.TestCase):
    def test_returns_exact_slices_with_document_metadata(self) -> None:
        document = Document(
            doc_id="guide.md",
            title="指南",
            text="ABCD EFG",
            source="docs/guide.md",
        )

        chunks = chunk_document(document, "v1", 6, 2)

        self.assertEqual(
            [(chunk.start, chunk.end, chunk.text) for chunk in chunks],
            [(0, 6, "ABCD E"), (4, 8, " EFG")],
        )
        self.assertEqual(len({chunk.chunk_id for chunk in chunks}), len(chunks))
        for chunk in chunks:
            with self.subTest(start=chunk.start):
                self.assertIsInstance(chunk, Chunk)
                self.assertEqual(chunk.doc_id, document.doc_id)
                self.assertEqual(chunk.document_version, "v1")
                self.assertEqual(chunk.title, document.title)
                self.assertEqual(chunk.source, document.source)
                self.assertEqual(chunk.section, ())

    def test_uses_chunk_start_when_a_chunk_spans_multiple_headings(self) -> None:
        prefix = "# 请求处理\n## 等待\n最多等五秒。\n## 重试\n"
        rule = "认证失败立即停止。"
        document = Document("requests.md", "请求处理", prefix + rule, "requests.md")

        chunks = chunk_document(document, "v1", chunk_size=len(prefix), overlap=0)

        self.assertEqual(
            [(chunk.text, chunk.section) for chunk in chunks],
            [(prefix, ("请求处理",)), (rule, ("请求处理", "重试"))],
        )
        for chunk in chunks:
            self.assertEqual(chunk.text, document.text[chunk.start : chunk.end])

    def test_overlapping_chunks_before_at_and_after_first_heading(self) -> None:
        text = "前言说明\n# 重试\n认证失败立即停止。"
        document = Document("guide.md", "指南", text, "docs/guide.md")

        chunks = chunk_document(document, "v1", chunk_size=9, overlap=4)

        self.assertEqual(
            [(chunk.start, chunk.section) for chunk in chunks],
            [(0, ()), (5, ("重试",)), (10, ("重试",))],
        )

    def test_plain_text_keeps_an_empty_section_even_with_heading_syntax(self) -> None:
        text = "# 重试\n认证失败立即停止。"
        document = Document("guide.txt", "指南", text, "docs/guide.txt")

        (chunk,) = chunk_document(document, "v1", chunk_size=len(text), overlap=0)

        self.assertEqual(chunk.section, ())

    def test_chunk_id_is_stable_and_distinguishes_inputs(self) -> None:
        document = Document("guide.md", "指南", "ABCD", "docs/guide.md")
        base_id = chunk_document(document, "v1", 6, 2)[0].chunk_id
        cases = (
            ("doc_id", replace(document, doc_id="other/guide.md"), "v1", 6, 2),
            ("version", document, "v2", 6, 2),
            ("chunk_size", document, "v1", 7, 2),
            ("overlap", document, "v1", 6, 1),
        )
        for changed, current_document, version, chunk_size, overlap in cases:
            with self.subTest(changed=changed):
                chunks = chunk_document(current_document, version, chunk_size, overlap)
                self.assertNotEqual(chunks[0].chunk_id, base_id)

        self.assertEqual(chunk_document(document, "v1", 6, 2)[0].chunk_id, base_id)

    def test_empty_document_still_checks_chunking_parameters(self) -> None:
        document = Document("empty.md", "空文档", "", "docs/empty.md")

        self.assertEqual(chunk_document(document, "v1", 6, 2), [])
        with self.assertRaisesRegex(ValueError, "Overlap must be less than chunk size"):
            chunk_document(document, "v1", 6, 6)

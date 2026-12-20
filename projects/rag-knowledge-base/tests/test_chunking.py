"""验证固定长度切分、章节和段落的划分以及文档片段记录。"""

import unittest
from dataclasses import replace

from rag_knowledge_base.chunking import (
    Chunk,
    build_paragraph_ranges,
    build_section_ranges,
    build_sentence_ranges,
    chunk_document,
    contains_partial_code_block,
    find_code_block_ranges,
    find_section_starts,
    merge_paragraph_ranges,
    prepare_chunks,
    split_by_heading_and_paragraph,
    split_oversized_paragraphs_by_sentence,
    split_oversized_ranges,
    split_recursively,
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


class FindCodeBlockRangesTests(unittest.TestCase):
    def test_includes_closing_line_but_excludes_following_blank_line(self) -> None:
        text = "说明\n```python\nprint(42)\n```\n\n结束"

        self.assertEqual(find_code_block_ranges(text), [(3, 27)])

    def test_multiple_blocks_preserve_comments_and_internal_blank_lines(self) -> None:
        first = "```python\r\n# 注释\r\n\r\nx = 1\r\n```\r\n"
        second = "```\r\n```"
        for gap in ("", "说明\r\n"):
            with self.subTest(gap=gap):
                text = first + gap + second
                ranges = find_code_block_ranges(text)

                self.assertEqual(
                    ranges, [(0, len(first)), (len(first) + len(gap), len(text))]
                )

    def test_returns_no_ranges_for_text_without_code_blocks(self) -> None:
        for text in ("", "# 标题\n普通正文", "行内 ``` 标记\n正文中的 ``` 标记"):
            with self.subTest(text=text):
                self.assertEqual(find_code_block_ranges(text), [])


class ContainsPartialCodeBlockTests(unittest.TestCase):
    def test_detects_the_start_middle_and_end_of_a_code_block(self) -> None:
        ranges = [(3, 27)]
        for start, end in ((3, 13), (13, 23), (23, 30)):
            with self.subTest(start=start, end=end):
                self.assertTrue(contains_partial_code_block(start, end, ranges))

    def test_ignores_complete_blocks_and_touching_boundaries(self) -> None:
        ranges = [(3, 27)]
        for start, end in ((0, 3), (27, 30), (3, 27), (0, 27), (3, 30), (0, 30)):
            with self.subTest(start=start, end=end):
                self.assertFalse(contains_partial_code_block(start, end, ranges))

    def test_detects_partial_overlap_with_either_block(self) -> None:
        ranges = [(3, 10), (15, 27)]
        self.assertTrue(contains_partial_code_block(0, 20, ranges))
        self.assertTrue(contains_partial_code_block(15, 20, ranges))
        self.assertTrue(contains_partial_code_block(5, 9, ranges))
        self.assertFalse(contains_partial_code_block(0, 30, ranges))

    def test_returns_false_without_code_blocks(self) -> None:
        self.assertFalse(contains_partial_code_block(0, 30, []))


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
    def test_course_example_with_and_without_a_separate_heading(self) -> None:
        text = (
            "## 重试规则\n"
            "只读查询首次尝试失败后，最多再试两次。认证失败立即停止。\n\n"
            "写入资料的操作不按这条规则自动重试。"
        )

        default_ranges = build_paragraph_ranges(text, 0, len(text), is_markdown=True)
        grouped_ranges = build_paragraph_ranges(
            text, 0, len(text), is_markdown=True, separate_headings=False
        )

        self.assertEqual(default_ranges, [(0, 8), (8, 38), (38, 56)])
        self.assertEqual(grouped_ranges, [(0, 38), (38, 56)])

    def test_disabling_heading_separation_keeps_code_blocks_intact(self) -> None:
        code = "```python\nx = 1\n\n# 注释\n```\n"
        text = "前言\n## 示例\n说明\n" + code + "结束"

        ranges = build_paragraph_ranges(
            text, 0, len(text), is_markdown=True, separate_headings=False
        )

        self.assertEqual(
            [text[start:end] for start, end in ranges],
            ["前言\n## 示例\n说明\n", code, "结束"],
        )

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


class BuildSentenceRangesTests(unittest.TestCase):
    def test_course_example_preserves_the_first_character_after_a_full_stop(
        self,
    ) -> None:
        text = (
            "## 重试规则\n只读查询首次尝试失败后，最多再试两次。认证失败立即停止。\n\n"
        )

        ranges = build_sentence_ranges(text, 0, len(text))

        self.assertEqual(ranges, [(0, 27), (27, 38)])
        start, end = ranges[1]
        self.assertEqual(text[start:end], "认证失败立即停止。\n\n")

    def test_uses_document_offsets_and_stops_at_the_paragraph_end(self) -> None:
        text = "前言\n\n甲。乙！\n\n下一段"

        ranges = build_sentence_ranges(text, 4, 10)

        self.assertEqual(ranges, [(4, 6), (6, 10)])

    def test_keeps_consecutive_endings_and_whitespace_with_the_sentence(self) -> None:
        text = "甲！ \t乙！？\n丙？丁"

        ranges = build_sentence_ranges(text, 0, len(text))

        self.assertEqual(
            [text[start:end] for start, end in ranges],
            ["甲！ \t", "乙！？\n", "丙？", "丁"],
        )

    def test_empty_range_and_text_without_sentence_endings(self) -> None:
        text = "甲，乙、丙"

        self.assertEqual(build_sentence_ranges(text, 2, 2), [])
        self.assertEqual(build_sentence_ranges(text, 0, len(text)), [(0, len(text))])


class SplitOversizedParagraphsBySentenceTests(unittest.TestCase):
    def test_course_example_splits_only_the_oversized_paragraph(self) -> None:
        text = (
            "## 重试规则\n"
            "只读查询首次尝试失败后，最多再试两次。认证失败立即停止。\n\n"
            "写入资料的操作不按这条规则自动重试。"
        )
        paragraphs = build_paragraph_ranges(
            text, 0, len(text), is_markdown=True, separate_headings=False
        )

        ranges = split_oversized_paragraphs_by_sentence(
            text, paragraphs, 31, is_markdown=True
        )

        self.assertEqual(ranges, [(0, 27), (27, 38), (38, 56)])

    def test_keeps_a_paragraph_at_the_limit_and_an_oversized_sentence(self) -> None:
        text = "甲。乙。\n\n丙。ABCDEFGH"

        ranges = split_oversized_paragraphs_by_sentence(
            text, [(0, 6), (6, 16)], 6, is_markdown=False
        )

        self.assertEqual(ranges, [(0, 6), (6, 8), (8, 16)])

    def test_skips_markdown_code_but_splits_the_following_paragraph(self) -> None:
        code = '```python\nmessage = "认证失败。立即停止。"\n```\n'
        text = "说明\n" + code + "第一句。第二句。"
        paragraphs = build_paragraph_ranges(
            text, 0, len(text), is_markdown=True, separate_headings=False
        )

        ranges = split_oversized_paragraphs_by_sentence(
            text, paragraphs, 6, is_markdown=True
        )

        self.assertEqual(
            [text[start:end] for start, end in ranges],
            ["说明\n", code, "第一句。", "第二句。"],
        )

    def test_backticks_in_plain_text_do_not_prevent_sentence_splitting(self) -> None:
        text = "```甲。乙！"

        ranges = split_oversized_paragraphs_by_sentence(
            text, [(0, len(text))], 5, is_markdown=False
        )

        self.assertEqual(ranges, [(0, 5), (5, 7)])


class MergeParagraphRangesTests(unittest.TestCase):
    def test_course_example_merges_whole_paragraphs_up_to_the_limit(self) -> None:
        paragraphs = [(0, 8), (8, 38), (38, 56)]
        cases = (
            (31, [(0, 8), (8, 38), (38, 56)]),
            (38, [(0, 38), (38, 56)]),
            (55, [(0, 38), (38, 56)]),
            (56, [(0, 56)]),
        )
        for chunk_size, expected in cases:
            with self.subTest(chunk_size=chunk_size):
                self.assertEqual(
                    merge_paragraph_ranges(paragraphs, chunk_size), expected
                )

    def test_merges_the_last_two_paragraphs_at_a_nonzero_offset(self) -> None:
        paragraphs = [(3, 12), (12, 16), (16, 20)]

        self.assertEqual(
            merge_paragraph_ranges(paragraphs, chunk_size=10), [(3, 12), (12, 20)]
        )

    def test_does_not_merge_across_a_gap(self) -> None:
        self.assertEqual(
            merge_paragraph_ranges([(0, 8), (10, 20)], chunk_size=30),
            [(0, 8), (10, 20)],
        )

    def test_empty_input_and_single_paragraph(self) -> None:
        self.assertEqual(merge_paragraph_ranges([], chunk_size=10), [])
        self.assertEqual(merge_paragraph_ranges([(5, 14)], chunk_size=10), [(5, 14)])


class SplitOversizedRangesTests(unittest.TestCase):
    def test_keeps_the_heading_and_splits_only_the_long_paragraph(self) -> None:
        text = "# 重试\nABCDEFGHIJKLMN"
        paragraphs = build_paragraph_ranges(text, 0, len(text), is_markdown=True)

        ranges = split_oversized_ranges(text, paragraphs, chunk_size=6)

        self.assertEqual(ranges, [(0, 5), (5, 11), (11, 17), (17, 19)])
        self.assertEqual(
            [text[start:end] for start, end in ranges],
            ["# 重试\n", "ABCDEF", "GHIJKL", "MN"],
        )

    def test_restarts_at_each_paragraph_and_preserves_document_offsets(self) -> None:
        text = "前言\n甲乙丙丁\n\nABCDEFGHIJKL"
        paragraphs = [(3, 9), (9, 21)]

        ranges = split_oversized_ranges(text, paragraphs, chunk_size=4)

        self.assertEqual(ranges, [(3, 7), (7, 9), (9, 13), (13, 17), (17, 21)])
        self.assertEqual("".join(text[start:end] for start, end in ranges), text[3:])

    def test_empty_input_and_paragraphs_within_the_limit(self) -> None:
        self.assertEqual(split_oversized_ranges("", [], 6), [])
        self.assertEqual(
            split_oversized_ranges("甲\n\nABCDEF", [(0, 3), (3, 9)], 6),
            [(0, 3), (3, 9)],
        )


class SplitByHeadingAndParagraphTests(unittest.TestCase):
    def test_validates_chunk_size_even_when_no_paragraph_needs_splitting(self) -> None:
        cases = (
            ("", 0, ValueError),
            ("", -1, ValueError),
            ("ABCD", 10.0, TypeError),
            ("A", True, TypeError),
        )
        for text, chunk_size, error in cases:
            with self.subTest(text=text, chunk_size=chunk_size):
                with self.assertRaises(error):
                    split_by_heading_and_paragraph(
                        text, [], chunk_size, is_markdown=True
                    )

    def test_oversized_paragraph_in_later_section_keeps_document_offsets(self) -> None:
        text = "# 等待\n五秒。\n# 重试\nABCDEFGH"
        sections = find_section_starts(text)

        result = split_by_heading_and_paragraph(text, sections, 6, is_markdown=True)

        self.assertEqual(
            result,
            [
                (0, 5, "# 等待\n"),
                (5, 9, "五秒。\n"),
                (9, 14, "# 重试\n"),
                (14, 20, "ABCDEF"),
                (20, 22, "GH"),
            ],
        )

    def test_merges_only_within_sections_even_when_the_document_fits(self) -> None:
        text = "# 等待\n五秒。\n# 重试\n最多两次。"
        sections = find_section_starts(text)

        result = split_by_heading_and_paragraph(
            text, sections, len(text), is_markdown=True
        )

        self.assertEqual(
            result, [(0, 9, "# 等待\n五秒。\n"), (9, 19, "# 重试\n最多两次。")]
        )

    def test_plain_text_merges_the_tail_with_the_next_complete_paragraph(self) -> None:
        text = "# 等待\nABCD\n\n\n甲\n\n乙乙"

        result = split_by_heading_and_paragraph(text, [], 8, is_markdown=False)

        self.assertEqual(
            result, [(0, 8, "# 等待\nABC"), (8, 15, "D\n\n\n甲\n\n"), (15, 17, "乙乙")]
        )

    def test_markdown_without_headings_keeps_code_with_comments_together(self) -> None:
        code = "```python\nx = 1\n\n# 注释\n```\n"
        text = "说明\n" + code + "结束"

        result = split_by_heading_and_paragraph(
            text, find_section_starts(text), len(code), is_markdown=True
        )

        self.assertEqual([part for _, _, part in result], ["说明\n", code, "结束"])
        self.assertEqual("".join(text[start:end] for start, end, _ in result), text)

    def test_empty_document_returns_no_chunks(self) -> None:
        self.assertEqual(
            split_by_heading_and_paragraph("", [], 10, is_markdown=True), []
        )


class SplitRecursivelyTests(unittest.TestCase):
    def test_course_example_keeps_the_heading_with_the_first_sentence(self) -> None:
        text = (
            "## 重试规则\n"
            "只读查询首次尝试失败后，最多再试两次。认证失败立即停止。\n\n"
            "写入资料的操作不按这条规则自动重试。"
        )

        result = split_recursively(text, 31, is_markdown=True)

        self.assertEqual(
            result,
            [
                (0, 27, "## 重试规则\n只读查询首次尝试失败后，最多再试两次。"),
                (27, 56, "认证失败立即停止。\n\n写入资料的操作不按这条规则自动重试。"),
            ],
        )

    def test_splits_only_the_oversized_sentence_by_character_count(self) -> None:
        text = "甲。乙。\n\n丙。ABCDEFGH"

        result = split_recursively(text, 6, is_markdown=False)

        self.assertEqual(
            result,
            [
                (0, 6, "甲。乙。\n\n"),
                (6, 8, "丙。"),
                (8, 14, "ABCDEF"),
                (14, 16, "GH"),
            ],
        )

    def test_keeps_a_short_document_with_multiple_headings_in_one_chunk(self) -> None:
        text = "# 等待\n五秒。\n# 重试\n最多两次。"

        result = split_recursively(text, 50, is_markdown=True)

        self.assertEqual(result, [(0, len(text), text)])

    def test_only_markdown_ignores_blank_lines_and_punctuation_inside_code(
        self,
    ) -> None:
        text = "```\n甲。\n\n乙。\n```"

        markdown = split_recursively(text, 9, is_markdown=True)
        plain_text = split_recursively(text, 9, is_markdown=False)

        self.assertEqual(markdown, [(0, 9, text[:9]), (9, len(text), text[9:])])
        self.assertEqual(plain_text, [(0, 8, text[:8]), (8, len(text), text[8:])])

    def test_empty_text_still_requires_a_positive_integer_chunk_size(self) -> None:
        self.assertEqual(split_recursively("", 6, is_markdown=True), [])

        cases = ((0, ValueError), (-1, ValueError), (6.0, TypeError), (True, TypeError))
        for chunk_size, error in cases:
            with self.subTest(chunk_size=chunk_size):
                with self.assertRaises(error):
                    split_recursively("", chunk_size, is_markdown=True)


class ChunkDocumentTests(unittest.TestCase):
    def test_strategy_controls_whether_a_chunk_can_span_sections(self) -> None:
        text = "# 请求处理\n## 重试\n认证失败立即停止。"
        document = Document("requests.md", "请求处理", text, "requests.md")

        fixed = chunk_document(document, "v1", len(text))
        by_heading = chunk_document(
            document, "v1", len(text), strategy="heading_and_paragraph"
        )

        self.assertEqual(
            fixed, chunk_document(document, "v1", len(text), strategy="fixed")
        )
        self.assertEqual([chunk.text for chunk in fixed], [text])
        self.assertEqual(
            [(chunk.start, chunk.end, chunk.section) for chunk in by_heading],
            [(0, 7, ("请求处理",)), (7, len(text), ("请求处理", "重试"))],
        )
        for chunk in by_heading:
            self.assertEqual(chunk.text, text[chunk.start : chunk.end])

    def test_recursive_strategy_assigns_sections_by_chunk_start(self) -> None:
        text = "# 请求处理\n## 重试\n稍后重试。认证失败立即停止。"
        document = Document("requests.md", "请求处理", text, "requests.md")

        chunks = chunk_document(document, "v1", 19, strategy="recursive")

        self.assertEqual(
            [(chunk.start, chunk.end, chunk.text, chunk.section) for chunk in chunks],
            [
                (0, 18, "# 请求处理\n## 重试\n稍后重试。", ("请求处理",)),
                (18, 27, "认证失败立即停止。", ("请求处理", "重试")),
            ],
        )
        self.assertEqual(
            chunks, chunk_document(document, "v1", 19, 0, strategy="recursive")
        )

    def test_recursive_code_block_handling_depends_on_the_source_extension(
        self,
    ) -> None:
        text = "```\n甲。\n\n乙。\n```"
        for source, boundary, partial in (
            ("guide.md", 9, True),
            ("guide.txt", 8, False),
        ):
            with self.subTest(source=source):
                document = Document(source, "指南", text, source)
                chunks = chunk_document(document, "v1", 9, strategy="recursive")
                self.assertEqual(
                    [chunk.text for chunk in chunks], [text[:boundary], text[boundary:]]
                )
                for chunk in chunks:
                    self.assertIs(chunk.has_partial_code_block, partial)

    def test_marks_only_partial_code_blocks_across_strategies(self) -> None:
        text = "说明\n```python\nprint(42)\n```\n\n结束"
        document = Document("D1", "示例", text, "example.md")
        cases = (
            ("fixed", 10, [True, True, True]),
            ("heading_and_paragraph", 10, [False, True, True, True]),
            ("recursive", 10, [False, True, True, True]),
            ("recursive", len(text), [False]),
        )
        for strategy, size, expected in cases:
            with self.subTest(strategy=strategy, chunk_size=size):
                chunks = chunk_document(document, "v1", size, strategy=strategy)

                self.assertEqual([c.has_partial_code_block for c in chunks], expected)
                for chunk in chunks:
                    self.assertEqual(chunk.text, text[chunk.start : chunk.end])

    def test_same_range_has_distinct_chunk_ids_for_different_strategies(self) -> None:
        document = Document("guide.txt", "指南", "# 等待\n# 重试", "docs/guide.txt")
        (fixed,) = chunk_document(document, "v1", 10)
        (by_heading,) = chunk_document(
            document, "v1", 10, strategy="heading_and_paragraph"
        )
        (recursive,) = chunk_document(document, "v1", 10, strategy="recursive")

        self.assertEqual(
            len({fixed.chunk_id, by_heading.chunk_id, recursive.chunk_id}), 3
        )
        self.assertEqual(replace(fixed, chunk_id=by_heading.chunk_id), by_heading)
        self.assertEqual(replace(fixed, chunk_id=recursive.chunk_id), recursive)

    def test_rejects_unknown_strategy(self) -> None:
        document = Document("guide.md", "指南", "ABCD", "docs/guide.md")

        with self.assertRaisesRegex(ValueError, "Invalid strategy"):
            chunk_document(document, "v1", 10, strategy="unknown")

    def test_heading_and_paragraph_defaults_to_zero_overlap(self) -> None:
        document = Document("guide.md", "指南", "# 等待\n五秒。", "docs/guide.md")
        strategy = "heading_and_paragraph"

        chunks = chunk_document(document, "v1", 6, strategy=strategy)

        self.assertEqual(
            [(chunk.start, chunk.end) for chunk in chunks], [(0, 5), (5, 8)]
        )
        self.assertEqual(
            chunks, chunk_document(document, "v1", 6, 0, strategy=strategy)
        )

    def test_non_overlapping_strategies_reject_invalid_overlap(self) -> None:
        document = Document("guide.md", "指南", "ABCD", "docs/guide.md")
        cases = (
            (1, ValueError),
            (-1, ValueError),
            (0.0, TypeError),
            (False, TypeError),
        )
        for strategy in ("heading_and_paragraph", "recursive"):
            for overlap, error in cases:
                with self.subTest(strategy=strategy, overlap=overlap):
                    with self.assertRaises(error):
                        chunk_document(document, "v1", 10, overlap, strategy=strategy)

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


class PrepareChunksTests(unittest.TestCase):
    def test_applies_the_selected_strategy_to_each_document_in_order(self) -> None:
        markdown = Document(
            "D1", "重试", "# 重试\n稍后重试。认证失败立即停止。", "retry.md"
        )
        plain_text = Document("D2", "等待", "最多等五秒。可以提前取消。", "wait.txt")

        for strategy in ("fixed", "heading_and_paragraph", "recursive"):
            with self.subTest(strategy=strategy):
                chunks = prepare_chunks(
                    [markdown, plain_text], "v2", 11, strategy=strategy
                )

                first = chunk_document(markdown, "v2", 11, 0, strategy=strategy)
                second = chunk_document(plain_text, "v2", 11, 0, strategy=strategy)
                self.assertEqual(chunks, first + second)

    def test_defaults_to_fixed_chunks_and_accepts_positional_overlap(self) -> None:
        documents = [Document("D1", "重试", "# 重试\n甲。乙。", "retry.md")]

        default = prepare_chunks(documents, "v1", 8)
        overlapping = prepare_chunks(documents, "v1", 8, 2)

        self.assertEqual([(c.start, c.end) for c in default], [(0, 8), (8, 9)])
        self.assertEqual([(c.start, c.end) for c in overlapping], [(0, 8), (6, 9)])

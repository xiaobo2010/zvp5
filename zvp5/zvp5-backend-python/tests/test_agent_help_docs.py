"""平台帮助知识库（静态文档）的检索契约。

帮助内容本身就是产品口径：长度（一节能放入一次工具结果）、关键词命中（模型问法多样，
但「临时密码」「时长」「封禁」这类核心词必须直接命中）、未命中时的回退（返回速查
而不是空串）都是可回归的。
"""

from __future__ import annotations

import pytest

from services.agent import help_docs

REQUIRED_IDS = [
    "overview",
    "login",
    "temp-password",
    "signup",
    "hours",
    "batch",
    "upload",
    "ai-agent",
    "ban",
    "faq",
]


def test_ten_sections_in_frozen_order() -> None:
    assert [section["id"] for section in help_docs.HELP_SECTIONS] == REQUIRED_IDS


@pytest.mark.parametrize("section", help_docs.HELP_SECTIONS, ids=lambda s: s["id"])
def test_section_shape(section) -> None:
    """一节 = 一个工具结果的一部分：非空、不超预算、有标题和关键词。"""
    assert section["title"]
    assert section["keywords"]
    body = section["body"]
    assert body.strip()
    assert len(body) <= help_docs.MAX_BODY_CHARS
    assert body.lstrip().startswith("## ")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("临时密码", "temp-password"),
        ("我的时长怎么还没加上", "hours"),
        ("被封禁了怎么办", "ban"),
        ("怎么报名活动", "signup"),
        ("批量登记怎么用", "batch"),
        ("平板传不了附件", "upload"),
        ("ZVAgent 怎么用", "ai-agent"),
        ("主设备换绑", "login"),
        ("这个平台是什么", "overview"),
    ],
)
def test_keyword_hits_return_the_matching_section(query, expected) -> None:
    result = help_docs.find_help(query)

    assert result["matched"] is True
    assert expected in result["sections"]
    assert help_docs.HELP_SECTIONS_BY_ID[expected]["body"] in result["answer"]


def test_multiple_hits_are_concatenated_in_document_order() -> None:
    """「批量登记」和「时长」同时出现：两节都要给，且顺序稳定（文档顺序）。"""
    result = help_docs.find_help("批量登记后时长怎么算")

    assert result["matched"] is True
    assert result["sections"] == sorted(
        result["sections"], key=REQUIRED_IDS.index
    )
    assert len(result["sections"]) >= 2
    assert "---" in result["answer"]


@pytest.mark.parametrize("query", ["", "   ", "量子纠缠", "zzzz", None])
def test_unknown_query_falls_back_to_the_quick_reference(query) -> None:
    result = help_docs.find_help(query)

    assert result["matched"] is False
    assert result["sections"] == [help_docs.QUICK_REFERENCE_ID]
    assert help_docs.HELP_SECTIONS_BY_ID["faq"]["body"] in result["answer"]
    # 回退结果要给模型提供「换个说法再试」的提示：全部标题都在索引里。
    for section in help_docs.HELP_SECTIONS:
        if section["id"] != help_docs.QUICK_REFERENCE_ID:
            assert section["title"] in result["answer"]


def test_agent_help_matches_direct_write_flow() -> None:
    """平台帮助不能把模型带回已下线的提案/确认按钮流程。"""
    answer = help_docs.find_help("ZVAgent 怎么用")["answer"]

    assert "直接执行" in answer
    assert "没有批准按钮" in answer
    assert "不会生成待确认提案" in answer
    assert "不需要本人确认、管理员授权或双人动态码" in answer
    assert "只生成**待确认提案**" not in answer
    assert "点确认才执行" not in answer

    faq = help_docs.HELP_SECTIONS_BY_ID["faq"]["body"]
    assert "无需提案确认" in faq
    assert "只出提案" not in faq

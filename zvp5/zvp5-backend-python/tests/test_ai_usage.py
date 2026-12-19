"""``services.ai.usage``：usage 解析与 token → 额度的折算。

这层保证的是**一个不变式**：token 列全 NULL ⟺ 该行的 units 是估算值。它一旦破了，
报表里「实扣」与「估算」会混在一列，对账时无法区分差异来源。

流式那一侧还要能处理真实的字节形态：一帧可能被 TCP 切成两段、多帧可能挤在一段、
最后一帧可能没有空行收尾。这些都用字节级用例覆盖——它们不会报错，只会在生产上
静默丢失 usage。
"""

from __future__ import annotations

import math

import pytest

from services.ai import usage


# ---------------------------------------------------------------------------
# usage dict → 五个 token 列（三个核心 + 两个缓存）
# ---------------------------------------------------------------------------


def test_token_fields_reads_the_three_upstream_numbers() -> None:
    fields = usage.token_fields(
        {"prompt_tokens": 11, "completion_tokens": 22, "total_tokens": 33}
    )

    assert fields == {
        "prompt_tokens": 11,
        "completion_tokens": 22,
        "total_tokens": 33,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
    }


def test_token_fields_keeps_missing_keys_as_none() -> None:
    """上游只报一部分就只落一部分：缺的那个是「没报」，不是 0。"""
    fields = usage.token_fields({"prompt_tokens": 5})

    assert fields == {
        "prompt_tokens": 5,
        "completion_tokens": None,
        "total_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
    }


def test_token_fields_never_invents_total_tokens() -> None:
    """不拿 prompt+completion 推算合计：上游合计可能含缓存/推理 token。"""
    fields = usage.token_fields({"prompt_tokens": 5, "completion_tokens": 7})

    assert fields["total_tokens"] is None


@pytest.mark.parametrize("usage_obj", [None, [], "usage", 42])
def test_token_fields_tolerates_non_dict(usage_obj) -> None:
    assert usage.token_fields(usage_obj) == {
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12", 12),  # 数字字符串认
        (12.0, 12),  # float 认（上游偶尔给 12.0）
        (True, None),  # bool 不认（它是 int 的子类）
        (-1, None),  # 负数不认
        ("abc", None),
        (None, None),
    ],
)
def test_token_fields_coerces_only_real_numbers(raw, expected) -> None:
    assert usage.token_fields({"total_tokens": raw})["total_tokens"] == expected


def test_has_tokens_requires_at_least_one_number() -> None:
    assert usage.has_tokens({"prompt_tokens": None, "completion_tokens": 0}) is True
    assert usage.has_tokens(
        {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    ) is False


# ---------------------------------------------------------------------------
# 缓存用量：三家上游的字段名 → 两个归一列
# ---------------------------------------------------------------------------
#
# 这一段的每个用例都对应一种**会静默算错命中率**的写法：字段名认错 → 命中率恒
# None；把 Anthropic 的 input_tokens 直接当分母 → 命中率大于 1；把「只有缓存字段」
# 当成「拿到了 usage」→ 该行 units 从实测退化成估算。


def test_cache_tokens_reads_openai_nested_details() -> None:
    """OpenAI：``prompt_tokens_details`` 里同时给命中与写入。"""
    fields = usage.token_fields(
        {
            "prompt_tokens": 1000,
            "prompt_tokens_details": {"cached_tokens": 64, "cache_write_tokens": 16},
        }
    )

    assert fields["cache_read_tokens"] == 64
    assert fields["cache_write_tokens"] == 16
    # OpenAI 的 prompt_tokens 本来就含命中部分，不做任何还原。
    assert fields["prompt_tokens"] == 1000


def test_cache_tokens_reads_anthropic_flat_fields_and_restores_prompt_tokens() -> None:
    """Anthropic：``input_tokens`` 只是未缓存部分，分母要还原成总输入。"""
    fields = usage.token_fields(
        {
            "input_tokens": 100,
            "cache_read_input_tokens": 40,
            "cache_creation_input_tokens": 20,
            "output_tokens": 9,
        }
    )

    assert (fields["cache_read_tokens"], fields["cache_write_tokens"]) == (40, 20)
    # 100 未缓存 + 40 命中 + 20 写入 = 160，这才是命中率的分母。
    assert fields["prompt_tokens"] == 160
    # total 只认上游：Anthropic 这个形状里没有 total_tokens，就留 None。
    assert fields["total_tokens"] is None


def test_anthropic_usage_without_cache_columns_keeps_prompt_tokens() -> None:
    """没有缓存列时 input_tokens 就是全部输入：还原结果与它相等。"""
    fields = usage.token_fields({"input_tokens": 100, "output_tokens": 7})

    assert fields["prompt_tokens"] == 100
    assert fields["cache_read_tokens"] is None
    assert fields["cache_write_tokens"] is None


def test_cache_tokens_sums_anthropic_ephemeral_ttl_tiers() -> None:
    """5 分钟 / 1 小时两档分开计价，但审计只有一列写入量：同一次调用相加。"""
    both = usage.token_fields(
        {
            "input_tokens": 1,
            "cache_creation": {
                "ephemeral_5m_input_tokens": 10,
                "ephemeral_1h_input_tokens": 5,
            },
        }
    )
    five_only = usage.token_fields(
        {"input_tokens": 1, "cache_creation": {"ephemeral_5m_input_tokens": 10}}
    )
    one_hour_only = usage.token_fields(
        {"input_tokens": 1, "cache_creation": {"ephemeral_1h_input_tokens": 5}}
    )

    assert both["cache_write_tokens"] == 15
    assert five_only["cache_write_tokens"] == 10
    assert one_hour_only["cache_write_tokens"] == 5


def test_cache_tokens_reads_deepseek_hit_tokens() -> None:
    """DeepSeek：服务端自动缓存，只报命中，没有「写入」的概念。"""
    fields = usage.token_fields(
        {"prompt_tokens": 500, "prompt_cache_hit_tokens": 384}
    )

    assert fields["cache_read_tokens"] == 384
    assert fields["cache_write_tokens"] is None


def test_cache_only_usage_is_not_counted_as_reported_usage() -> None:
    """只有缓存字段 = 没拿到 usage：不能把该行的 units 从估算变成实测。"""
    fields = usage.token_fields(
        {"prompt_tokens_details": {"cached_tokens": 64}}
    )

    assert fields["cache_read_tokens"] == 64
    assert fields["prompt_tokens"] is None
    assert usage.has_tokens(fields) is False


# ---------------------------------------------------------------------------
# 折算
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("total", "units"),
    [
        (0, 1),  # 至少 1：调用发生过
        (None, 1),
        (1, 1),
        (1000, 1),
        (1001, 2),
        (2500, 3),
    ],
)
def test_af_units_at_base_rate_is_the_pre_change_formula(total, units) -> None:
    """基准价下与改造前一致：``max(1, ceil(total / 1000))``。"""
    assert usage.af_units(total, 1.0) == units


@pytest.mark.parametrize(
    ("total", "rate", "af"),
    [
        (1000, 1.0, 1),
        (1000, 2.0, 2),
        (1500, 2.0, 3),
        (1200, 0.5, 1),  # 0.6 → 1（下限）
        (10_000, 0.01, 1),  # 0.1 → 1
        (2000, 0, 2),  # rate<=0 视为 1
        (2000, -3, 2),
        (2000, float("nan"), 2),
        (2000, float("inf"), 2),
        (333, "2", 1),  # 非数字倍率回 1.0
    ],
)
def test_af_units_multiplies_by_rate_and_never_drops_below_one(
    total, rate, af
) -> None:
    assert usage.af_units(total, rate) == af


def test_af_units_does_not_lose_a_unit_to_float_dust() -> None:
    """``round(..., 9)`` 防止浮点误差：本应整除的组合不能多收 1 AF。"""
    assert usage.af_units(3000, 1.0) == 3
    assert usage.af_units(700, 1.4) == 1  # 0.98
    assert usage.af_units(5000, 0.2) == 1  # 1.0000000000000002 的浮点误差样例
    assert usage.af_units(10_000, 0.1) == 1


def test_estimate_af_uses_the_same_thousand_token_divisor() -> None:
    """估算口径与实测口径**同量纲**（旧实现差 1000 倍，本版修掉）。"""
    assert usage.estimate_tokens_from_chars(4000, 4000) == 2000
    assert usage.estimate_af(0, 0) == 1
    assert usage.estimate_af(4, 0) == 1  # 1 token → 1 AF
    assert usage.estimate_af(4000, 4000) == 2  # 2000 token → 2 AF
    assert usage.estimate_af(4000, 4000) == usage.af_units(2000, 1.0)
    assert usage.estimate_af(4000, 4000, rate=2.0) == 4


def test_estimate_units_is_an_alias_of_estimate_af() -> None:
    """旧函数名保留，但返回值改成了 AF。"""
    for prompt_chars in (0, 1, 3, 999, 12345):
        for completion_chars in (0, 7, 4000):
            for rate in (1.0, 0.5, 2.5):
                assert usage.estimate_units(
                    prompt_chars, completion_chars, rate
                ) == usage.estimate_af(prompt_chars, completion_chars, rate)


def test_prompt_chars_serialises_messages_and_never_stores_them() -> None:
    payload = {"messages": [{"role": "user", "content": "你好"}]}

    assert usage.prompt_chars(payload) == len(
        '[{"role": "user", "content": "你好"}]'
    )


def test_prompt_chars_tolerates_junk() -> None:
    assert usage.prompt_chars({}) == 2  # "[]"
    assert usage.prompt_chars(None) == 0
    assert usage.prompt_chars({"messages": object()}) == 0


# ---------------------------------------------------------------------------
# 流式：增量解析 usage 帧
# ---------------------------------------------------------------------------

USAGE_FRAME = b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":5,"total_tokens":12}}\n\n'
DELTA_FRAME = b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
DONE_FRAME = b"data: [DONE]\n\n"


def test_tracker_ignores_delta_frames_without_usage() -> None:
    tracker = usage.StreamUsageTracker()
    tracker.feed(DELTA_FRAME)
    tracker.feed(DONE_FRAME)
    tracker.close()

    assert tracker.captured is False
    assert tracker.total_tokens is None


def test_tracker_reads_the_usage_frame() -> None:
    tracker = usage.StreamUsageTracker()
    tracker.feed(DELTA_FRAME)
    tracker.feed(USAGE_FRAME)
    tracker.feed(DONE_FRAME)
    tracker.close()

    assert tracker.captured is True
    assert (tracker.prompt_tokens, tracker.completion_tokens) == (7, 5)
    assert tracker.total_tokens == 12


CACHE_USAGE_FRAME = b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":5,"total_tokens":12,"prompt_tokens_details":{"cached_tokens":6}}}\n\n'


def test_tracker_captures_the_cache_columns_from_the_usage_frame() -> None:
    """缓存列也要从流式 usage 帧里带出来，否则流式调用的命中率恒为 None。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(DELTA_FRAME)
    tracker.feed(CACHE_USAGE_FRAME)
    tracker.close()

    assert tracker.captured is True
    assert tracker.cache_read_tokens == 6
    assert tracker.cache_write_tokens is None


def test_tracker_survives_a_frame_split_across_chunks() -> None:
    """TCP 切片是常态：一帧被切成三段也必须能拼出来。"""
    tracker = usage.StreamUsageTracker()
    for piece in (USAGE_FRAME[:20], USAGE_FRAME[20:50], USAGE_FRAME[50:]):
        tracker.feed(piece)
    tracker.close()

    assert tracker.total_tokens == 12


def test_tracker_handles_several_frames_in_one_chunk() -> None:
    tracker = usage.StreamUsageTracker()
    tracker.feed(DELTA_FRAME + USAGE_FRAME + DONE_FRAME)
    tracker.close()

    assert tracker.total_tokens == 12


def test_tracker_releases_consumed_frames_from_its_buffer() -> None:
    """已解析的帧立即从缓冲区移除（bytearray 原地删除，不整段复制）。"""
    tracker = usage.StreamUsageTracker()

    for _ in range(1000):
        tracker.feed(DELTA_FRAME)
        assert tracker._buffer == bytearray()

    assert tracker.content_chars == 2000
    assert tracker.captured is False


def test_tracker_parses_the_last_frame_without_a_trailing_blank_line() -> None:
    """上游可能在最后一帧后直接关连接：没有空行收尾也要读出来。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(b'data: {"usage":{"total_tokens":9}}')
    tracker.close()

    assert tracker.total_tokens == 9


def test_tracker_handles_crlf_frames() -> None:
    tracker = usage.StreamUsageTracker()
    tracker.feed(
        b'data: {"usage":{"total_tokens":3}}\r\n\r\n'
    )
    tracker.close()

    assert tracker.total_tokens == 3


def test_tracker_keeps_the_last_usage_when_upstream_repeats_it() -> None:
    """有的实现逐帧带累计 usage：取最后一份（最完整）。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(b'data: {"usage":{"total_tokens":1}}\n\n')
    tracker.feed(b'data: {"usage":{"total_tokens":2}}\n\n')
    tracker.close()

    assert tracker.total_tokens == 2


def test_tracker_tolerates_malformed_json() -> None:
    tracker = usage.StreamUsageTracker()
    tracker.feed(b"data: {not json}\n\n")
    tracker.feed(USAGE_FRAME)
    tracker.close()

    assert tracker.total_tokens == 12


def test_tracker_tolerates_non_sse_bytes_and_does_not_grow_without_bound() -> None:
    """上游输出的不是 SSE：缓冲区超限即丢弃，不会无限占用内存。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(b"x" * (usage.MAX_BUFFER_BYTES + 1))
    tracker.close()

    assert tracker.captured is False


def test_tracker_ignores_empty_and_non_bytes_chunks() -> None:
    tracker = usage.StreamUsageTracker()
    tracker.feed(b"")
    tracker.feed("not bytes")  # type: ignore[arg-type]
    tracker.close()

    assert tracker.captured is False


def test_tracker_usage_frame_with_empty_usage_is_not_captured() -> None:
    """``"usage": null`` 是「这次没报」，不是「0 个 token」。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(b'data: {"choices":[],"usage":null}\n\n')
    tracker.close()

    assert tracker.captured is False


def test_end_to_end_units_match_the_formula() -> None:
    """流式拿到 usage 时，units 与 token 列同源（使用同一换算规则）。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(USAGE_FRAME)
    tracker.close()

    assert usage.af_units(tracker.total_tokens, 1.0) == 1
    assert math.ceil(12 / 1000) == 1


# ---------------------------------------------------------------------------
# 完成侧字符数：只统计正文，不统计 SSE 帧封装
# ---------------------------------------------------------------------------


def test_tracker_counts_only_the_content_delta_chars() -> None:
    """估算口径的正确来源：``delta.content`` 的字符数（帧封装不计入）。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(DELTA_FRAME)  # content = "hi"
    tracker.feed(
        'data: {"choices":[{"delta":{"reasoning_content":"想一想"}}]}\n\n'.encode()
    )
    tracker.feed(DONE_FRAME)
    tracker.close()

    assert tracker.content_chars == 2 + 3


def test_tracker_content_chars_ignores_frame_overhead() -> None:
    """同样的正文，帧封装越大 ``content_chars`` 不变（按字节估会放大数倍）。"""
    fat = b'data: {"id":"x","object":"chat.completion.chunk","created":1,"model":"m","choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":null}]}\n\n'
    lean = b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'

    fat_tracker = usage.StreamUsageTracker()
    fat_tracker.feed(fat)
    fat_tracker.close()
    lean_tracker = usage.StreamUsageTracker()
    lean_tracker.feed(lean)
    lean_tracker.close()

    assert fat_tracker.content_chars == lean_tracker.content_chars == 2
    assert fat_tracker.content_chars < len(fat)


def test_tracker_content_chars_tolerates_usage_and_done_frames() -> None:
    """usage 帧 / ``[DONE]`` / 异常 JSON 都不贡献字符数。"""
    tracker = usage.StreamUsageTracker()
    tracker.feed(USAGE_FRAME)
    tracker.feed(b"data: {not json}\n\n")
    tracker.feed(b": keep-alive\n\n")
    tracker.feed(DONE_FRAME)
    tracker.close()

    assert tracker.content_chars == 0

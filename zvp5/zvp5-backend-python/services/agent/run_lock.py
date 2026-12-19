"""显式 provider 约束的持久化编码（借 ``AI_RUNS.MODEL`` 一列，零 DDL）。

为什么需要它：显式 ``provider`` 原来只活在进程内（``_OVERRIDES`` + ``run_cache``
元信息）。进程重启后 queued 的 run 会续跑、run_cache 会被 LRU 淘汰——两种情况下
内存里的约束都没了，run 退回自动路由：用户明确要求「只跑这一家」，实际却可能
跑到任意候选上。这里把约束编码进唯一一个既有可写列（``AI_RUNS.MODEL``：允许
NULL、``VARCHAR2(120)``），零 DDL 换来跨重启/跨淘汰的硬锁。

编码形态：``lock:<provider>``。``provider`` 必须是规范名
（``[a-z0-9][a-z0-9_-]{1,63}``，与 ``credentials._NAME_PATTERN`` 同一口径，
建渠道时已经按它校验过），所以整串最长 69 字符，远低于列宽 120。

判定规则（**fail-closed**）：

* 没有前缀 → 不是锁，``marked=False``。列里就是「本次提交的模型记录」。
* 有前缀且后缀合法 → ``marked=True``，``provider`` 是规范名。
* 有前缀但后缀非法（空串、大写、空格、超长……）→ ``marked=True`` 且
  ``provider is None``，即**损坏**。调用方必须当失败处理（run failed +
  ``AI_RUN_PROVIDER_LOCK_INVALID``），不允许「读不懂就当没约束」地自动执行——
  那正好是用户明令禁止的行为。

因此 ``AI_RUNS.MODEL`` 有两种互斥语义：普通模型名记录（可 NULL），或被保留
前缀占用的 provider 锁。锁标记只用于存储与判定，不得作为模型名外泄
（``run_queue.run_view`` 会把它显示成 ``model=None``）。

写侧还有一条边界：自动路径的模型记录是**用户可控**的（scene 的按次模型、定时
任务里解析不了的裸文本）。名字字面写成 ``lock:openai`` 时落库会被误读成锁，所以
:func:`stored_model` / :func:`is_reserved` 把任何保留前缀（大小写不敏感、含损坏
形态）挡在写库之前——该列不参与选路，**只丢记录、不丢执行**。

``lock:`` 是保留前缀：模型名理论上可以包含冒号，但那种名字会在这里被判成锁，
结果是按锁语义 fail-closed（宁可不执行，也不推断）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: 保留前缀。大小写不敏感地识别（只认前缀，后缀仍按规范名严格校验）。
LOCK_PREFIX = "lock:"

#: 规范 provider 名：与 ``services.ai.credentials._NAME_PATTERN`` 逐字一致。
PROVIDER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")

#: ``AI_RUNS.MODEL`` 的列宽。``lock:`` + 64 字符名 = 69，留足余量。
MAX_LENGTH = 120


@dataclass(frozen=True)
class LockMark:
    """一次解码结果：``marked`` 表示「这一列被锁占用」，``provider`` 是规范名。"""

    marked: bool
    provider: str | None

    @property
    def corrupt(self) -> bool:
        """有前缀但后缀非法：调用方必须 fail-closed。"""
        return self.marked and self.provider is None


#: 未标记（普通模型名记录，或 NULL）。
UNMARKED = LockMark(marked=False, provider=None)


def encode(provider: object) -> str:
    """规范 provider 名 → ``lock:<provider>``；非法名字抛 ``ValueError``。

    只做「能编码」的校验，不做目录可见性判断（那是选路层的事）。名字统一转小写：
    渠道名校验本来就只允许小写，历史数据的混合大小写在这里归一，解码侧因此可以
    保持严格（大写后缀 = 被改过 = 损坏）。
    """
    name = str(provider or "").strip().lower()
    if not PROVIDER_PATTERN.match(name):
        raise ValueError(f"provider name is not lockable: {provider!r}")
    encoded = f"{LOCK_PREFIX}{name}"
    if len(encoded) > MAX_LENGTH:  # 实际到不了；作为列宽契约的显式守卫
        raise ValueError("provider lock marker exceeds the model column width")
    return encoded


def decode(value: object) -> LockMark:
    """``AI_RUNS.MODEL`` 的值 → :class:`LockMark`（纯函数，不抛异常）。

    非字符串 / 空串 / 无前缀 → :data:`UNMARKED`；有前缀但后缀不是规范名 →
    ``LockMark(marked=True, provider=None)``（损坏）。
    """
    if not isinstance(value, str):
        return UNMARKED
    text = value.strip()
    if not text or text[: len(LOCK_PREFIX)].lower() != LOCK_PREFIX:
        return UNMARKED
    suffix = text[len(LOCK_PREFIX) :].strip()
    if not PROVIDER_PATTERN.match(suffix):
        return LockMark(marked=True, provider=None)
    return LockMark(marked=True, provider=suffix)


def is_marked(value: object) -> bool:
    """这一列是否被锁占用（含损坏）。"""
    return decode(value).marked


def is_reserved(value: object) -> bool:
    """值是否占用了保留前缀（大小写不敏感，后缀合法与否都算）。

    自动路径的模型名是**用户/任务可控**的：定时任务里写过 ``lock:openai`` 这类
    名字时，落库后会被解码器当成显式锁。写侧先用这个判据把它拦掉。
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    return bool(text) and text[: len(LOCK_PREFIX)].lower() == LOCK_PREFIX


def stored_model(model: object) -> str | None:
    """自动 run 写进 ``AI_RUNS.MODEL`` 的「模型记录」：保留前缀一律不写。

    这里只影响**记录**（该列不参与执行：执行模型取 ``conversation.model`` 或本次
    覆盖）。所以对前缀冲突的模型名，正确做法是「不记录」而不是拒绝提交——拒绝会
    把一次本来能跑的自动 run 变成失败，等于用保留字绑住了执行。
    """
    if not isinstance(model, str):
        return None
    text = model.strip()
    if not text or is_reserved(text):
        return None
    return text


def provider_of(value: object) -> str | None:
    """锁定的 provider 名；未标记与损坏都返回 ``None``（区分用 :func:`decode`）。"""
    return decode(value).provider


__all__ = [
    "LOCK_PREFIX",
    "MAX_LENGTH",
    "PROVIDER_PATTERN",
    "LockMark",
    "UNMARKED",
    "decode",
    "encode",
    "is_marked",
    "is_reserved",
    "provider_of",
    "stored_model",
]

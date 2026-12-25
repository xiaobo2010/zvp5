"""把 Web SSH 的键盘字节流还原成「执行过的命令行」。

终端里没有「一条命令」这种东西：服务端拿到的是一串按键（可打印字符、退格、
回车、方向键的 ANSI 转义序列、Ctrl-C、粘贴进来的多行文本）。要在审计里留下
「谁执行了什么」，只能自己维护一个行缓冲，按**发送给 PTY 的原始输入**重建。

为什么是重建而不是「从 shell 要历史」：PTY 里的目标是远端真实服务器，可能
只给了普通用户，读 ``~/.bash_history`` 既不可靠（非交互/不同 shell/被清空）
又超出本服务的管理边界。审计的定位是「操作留痕」，能还原到命令行级别就够。

边界规则（每条都有单测钉住）：

* 可打印字符（含中文等多字节字符，``input.data`` 是 ``str``）追加进缓冲。
* ``\\x7f`` / ``\\b`` 退格删一个字符 —— 否则改错重打会把两版混成一条假命令。
* ``\\r`` / ``\\n`` 结束一行；``\\r\\n`` 只算一次（xterm 两种都发）。
* ANSI CSI/OSC 转义序列整体跳过：方向键 ``\\x1b[A`` 是「从历史里调命令」，
  把它记成命令行纯属噪声。转义序列可能被切成两帧，状态跨 ``feed`` 保留。
* ``\\x03``（Ctrl-C）：当前行有内容时补 ``^C`` 记一条，让「敲了一半被打断」
  也留痕；空行直接丢弃。
* ``\\x15``（Ctrl-U）清空当前行；``\\x17``（Ctrl-W）删除最后一个词，与
  shell 行编辑保持一致。
* 单行上限 :data:`MAX_COMMAND_CHARS`，超出部分丢弃并标记 ``…(truncated)``：
  误解是把 ``cat`` 大文件的内容粘进终端，不设上限会按 8KB/帧灌进日志库。
* 未闭合的转义序列超过 :data:`MAX_ESCAPE_CHARS` 就整行作废、丢到下一个换行
  重同步：否则一个始终不结束的 OSC 会把之后所有输入都缓冲掉，变成审计盲区。
* 纯空白行不记。
* 一次 ``feed`` 可以产出多行（粘贴多行脚本）。

已知取舍：Tab 只触发远端补全，不进入缓冲；补全后 shell 实际执行的命令可能
与缓冲不同（补全结果只在终端输出里）。这里不推断补全结果，宁可少记也不记错。
"""

from __future__ import annotations

import re

MAX_COMMAND_CHARS = 512
MAX_COMMAND_OUTPUT_CHARS = 16000
TRUNCATED_MARK = "…(truncated)"
INTERRUPT_MARK = "^C"

_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-_]"
)
# 未闭合转义序列的容忍长度。正常的 CSI/OSC 都在几十字节内结束；一直不结束
# 只能是异常客户端，不能让它无限缓冲后续输入（否则会形成审计盲区）。
MAX_ESCAPE_CHARS = 64

_CSI_FINAL_MIN = "@"
_CSI_FINAL_MAX = "~"

_BACKSPACE = ("\x7f", "\b")


class CommandLineBuffer:
    """输入字节流 → 完整命令行列表。纯状态机，无 I/O，可单测。

    ``feed`` 返回本次输入**结束掉**的行；未结束的剩余部分留在缓冲里，等下一条
    输入（或 Ctrl-C）再产出。会话结束时是否冲刷剩余部分由调用方决定——半行
    没按回车，远端并没有执行，本模块默认不把它当成命令。

    ``unsupported`` 记录无法在服务端可靠推断结果的编辑键（Tab 补全、上下键历史、
    Ctrl-R/Ctrl-V、未知 CSI 等）。调用方据此拒绝整帧输入，避免影子缓冲与真实
    shell 不一致造成绕过。
    """

    def __init__(self, limit: int = MAX_COMMAND_CHARS) -> None:
        self._limit = limit
        self._chars: list[str] = []
        self._cursor = 0
        self._truncated = False
        # "text" | "esc" | "csi" | "osc" | "osc_esc" | "discard"
        self._state = "text"
        self._escape_len = 0
        self._csi_buf = ""
        self._swallow_lf = False
        self._backslash_pending = False
        self.unsupported: str | None = None

    # -- 对外 ---------------------------------------------------------------

    def feed(self, data: str) -> list[str]:
        lines: list[str] = []
        for char in data:
            self._consume(char, lines)
        return lines

    @property
    def pending(self) -> str:
        """当前未结束的行（截断标记已含）。供调试/测试用。"""
        return self._take()

    def flush_interrupt(self) -> list[str]:
        """把当前行以 ``^C`` 收尾；空行不产出。"""
        if not self._chars:
            return []
        line = self._take()
        self._reset()
        return [f"{line}{INTERRUPT_MARK}"]

    # -- 内部 ---------------------------------------------------------------

    def _consume(self, char: str, lines: list[str]) -> None:
        if self._state == "discard":
            # 已污染的输入行：丢到下一个换行为止，再回到正常解析。记一条
            # 拼接出来的假命令比不记更糟——远端到底执行了什么无从得知。
            if char in ("\r", "\n"):
                self._swallow_lf = char == "\r"
                self._state = "text"
            return
        if self._state != "text":
            self._escape_len += 1
            if self._escape_len > MAX_ESCAPE_CHARS:
                # 异常客户端/恶意输入：未闭合序列不能一直缓冲输入，整行作废并重同步。
                self._state = "discard"
                self._escape_len = 0
                self._reset()
                return
            self._consume_escape(char)
            if self._state == "text":
                self._escape_len = 0
            return

        if self._backslash_pending:
            self._backslash_pending = False
            if char == "\n":
                # 反斜杠续行：不结束逻辑行，删掉续行符继续累积。
                self._pop_before_cursor()
                return
            if char == "\r":
                self._pop_before_cursor()
                self._swallow_lf = True
                return

        if self._swallow_lf:
            # 上一个字符是 \r，紧跟的 \n 属于同一个回车。
            self._swallow_lf = False
            if char == "\n":
                return

        if char == "\x1b":
            self._state = "esc"
            self._escape_len = 0
            return
        if char in ("\r", "\n"):
            self._swallow_lf = char == "\r"
            self._end_line(lines)
            return
        if char == "\t":
            # Tab 补全结果只在远端回显里，服务端无法推断。
            self.unsupported = "tab_completion"
            return
        if char == "\x12":
            self.unsupported = "reverse_search"
            return
        if char == "\x16":
            self.unsupported = "literal_insert"
            return
        if char in _BACKSPACE:
            self._pop_before_cursor()
            return
        if char == "\x15":
            # Ctrl-U：清空当前行。
            self._reset()
            return
        if char == "\x17":
            # Ctrl-W：删除光标前的最后一个词（先吞掉尾部空白，再删到上一个空白）。
            while self._cursor > 0 and self._chars[self._cursor - 1].isspace():
                self._pop_before_cursor()
            while self._cursor > 0 and not self._chars[self._cursor - 1].isspace():
                self._pop_before_cursor()
            return
        if char == "\x03":
            lines.extend(self.flush_interrupt())
            return
        if char == "\\":
            self._append(char)
            self._backslash_pending = True
            return
        if char < " " or char == "\x7f":
            # 其余 C0 控制符可能改变行编辑状态（Home/End/Kill 等），拒绝放行。
            self.unsupported = "control_character"
            return
        self._append(char)

    def _consume_escape(self, char: str) -> None:
        if self._state == "esc":
            if char == "[":
                self._state = "csi"
                self._csi_buf = ""
            elif char == "]":
                self._state = "osc"
                self.unsupported = "osc_sequence"
            elif char == "\x1b":
                # 连续 ESC 是新一轮序列的开头，状态不前进也不退出。
                self._state = "esc"
            else:
                # 两字符转义（Alt+key 等）可能触发 shell 行编辑，无法安全建模。
                self.unsupported = "escape_sequence"
                self._state = "text"
            return
        if self._state == "csi":
            # CSI 的最后一个字节落在 0x40-0x7E，参数与中间字节在此之前。
            if _CSI_FINAL_MIN <= char <= _CSI_FINAL_MAX:
                params = self._csi_buf
                self._csi_buf = ""
                self._state = "text"
                self._handle_csi(params, char)
            else:
                self._csi_buf += char
            return
        if self._state == "osc":
            if char == "\x07":
                self._state = "text"
            elif char == "\x1b":
                self._state = "osc_esc"
            return
        # ``osc_esc``：OSC 的结束符是 ST（ESC \），ESC 后不是反斜杠说明还在 OSC 里。
        self._state = "text" if char == "\\" else "osc"

    def _handle_csi(self, params: str, final: str) -> None:
        if ";" in params:
            # 带修饰键的序列（Ctrl/Alt+方向键等）行编辑语义不同，拒绝放行。
            self.unsupported = "csi_sequence"
            return
        first = params
        if final == "~":
            if first in ("", "1", "7"):
                self._cursor = 0
            elif first in ("4", "8"):
                self._cursor = len(self._chars)
            elif first == "3":
                if self._cursor < len(self._chars):
                    self._chars.pop(self._cursor)
            elif first in ("200", "201"):
                # bracketed paste 包装：剥离后按普通粘贴校验内容。
                return
            else:
                self.unsupported = "csi_sequence"
            return
        if final in ("A", "B"):
            self.unsupported = "history_command"
            return
        if final in ("D", "C", "H", "F"):
            if first not in ("", "1"):
                self.unsupported = "csi_sequence"
                return
            if final == "D":
                self._cursor = max(0, self._cursor - 1)
            elif final == "C":
                self._cursor = min(len(self._chars), self._cursor + 1)
            elif final == "H":
                self._cursor = 0
            else:
                self._cursor = len(self._chars)
            return
        self.unsupported = "csi_sequence"

    def _pop_before_cursor(self) -> None:
        if self._cursor > 0:
            self._chars.pop(self._cursor - 1)
            self._cursor -= 1

    def _append(self, char: str) -> None:
        if len(self._chars) >= self._limit:
            # 截断是粘性的：后面的退格删不到已经丢弃的内容。
            self._truncated = True
            return
        self._chars.insert(self._cursor, char)
        self._cursor += 1

    def _take(self) -> str:
        text = "".join(self._chars)
        return f"{text}{TRUNCATED_MARK}" if self._truncated else text

    def _reset(self) -> None:
        self._chars = []
        self._cursor = 0
        self._truncated = False
        self._backslash_pending = False

    def _end_line(self, lines: list[str]) -> None:
        text = self._take()
        self._reset()
        if text.strip():
            lines.append(text)


def strip_ansi(text: str) -> str:
    """去掉终端颜色/光标控制序列，保留可见回显正文。"""
    if not text:
        return ""
    cleaned = _ANSI_RE.sub("", text)
    return cleaned.replace("\r\n", "\n").replace("\r", "")


class SessionTranscript:
    """把「当前命令」与其后的终端回显配对，供命令审计落库。

    输入泵在命令结束（回车 / Ctrl-C）时登记命令；输出泵把之后到达的每个分片
    追加到当前命令。下一条命令到来或会话结束时，上一条命令连同回显一起封口。
    输出总量上限 :data:`MAX_COMMAND_OUTPUT_CHARS`，超出部分只置截断标记——
    否则一次 ``cat`` 大文件就会把审计库灌满。
    """

    def __init__(self, limit: int = MAX_COMMAND_OUTPUT_CHARS) -> None:
        self._limit = limit
        self._command: str | None = None
        self._output: list[str] = []
        self._output_chars = 0
        self._truncated = False

    def start_command(self, command: str) -> tuple[str, str, bool] | None:
        """登记新命令并返回上一条已封口的 ``(command, output, truncated)``。"""
        completed = self.finish()
        self._command = command
        self._output = []
        self._output_chars = 0
        self._truncated = False
        return completed

    def append_output(self, chunk: str) -> None:
        """把输出分片追加到当前命令；没有命令在执行时丢弃（提示符/横幅）。"""
        if self._command is None or not chunk:
            return
        remaining = self._limit - self._output_chars
        if remaining <= 0:
            self._truncated = True
            return
        piece = chunk[:remaining]
        if len(chunk) > remaining:
            self._truncated = True
        self._output.append(piece)
        self._output_chars += len(piece)

    def finish(self) -> tuple[str, str, bool] | None:
        """封口当前命令，返回 ``(command, output, truncated)``；无命令返回 None。"""
        if self._command is None:
            return None
        output = strip_ansi("".join(self._output))
        if self._truncated:
            output = f"{output}\n{TRUNCATED_MARK}" if output else TRUNCATED_MARK
        completed = (self._command, output, self._truncated)
        self._command = None
        self._output = []
        self._output_chars = 0
        self._truncated = False
        return completed


__all__ = [
    "CommandLineBuffer",
    "MAX_COMMAND_CHARS",
    "MAX_COMMAND_OUTPUT_CHARS",
    "SessionTranscript",
    "TRUNCATED_MARK",
    "strip_ansi",
]

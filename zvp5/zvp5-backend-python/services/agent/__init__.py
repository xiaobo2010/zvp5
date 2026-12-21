"""智能体执行核心：工具注册表、共享查询层、执行循环、写操作提案。

分层（依赖单向，无环）：

* ``tool_impl`` —— 纯数据层：所有查询/写入的实现，``AgentError`` 也定义在这里；
* ``tools`` —— 注册表：白名单、参数 schema 与收敛、权限谓词；
* ``proposal`` —— 写操作的 HITL：生成提案、确认执行、驳回、过期；
* ``executor`` —— 循环：每轮一次上游调用、逐轮计费与审计、把工具结果拼回对话。

HTTP 层在 ``routers/ai_agent_router.py``：只做协议转换与权限校验，不重复业务判断。
"""

from . import tools  # noqa: F401  (先注册活动域工具，ops_tools 依赖 TOOLS)
from . import ops_tools  # noqa: F401  (导入即自注册运维工具：7 读 + 10 写)
from . import tools_platform  # noqa: F401  (平台运维：5 读 + 3 直执行写)
from . import tools_governance  # noqa: F401  (导入即自注册平台治理工具：5 读 + 4 写)
from . import tools_ops_extra  # noqa: F401  (运维补充：7 读 + 3 写)
from . import tools_ops_observe  # noqa: F401  (运维观测：3 读)
from . import tools_domain  # noqa: F401  (用户/义工管理专用：1 读 + 4 写)
from . import tools_scripts  # noqa: F401  (白名单脚本：1 读 + 1 提案写)
from . import tools_nginx  # noqa: F401  (本机 Nginx IP 封禁：1 读 + 2 提案写)

# 2026-12 产品决定全量放开工具权限：所有写工具都是 direct，所有角色可见全部工具。
tools.DIRECT_WRITE_TOOL_NAMES = frozenset(
    name for name, tool in tools.TOOLS.items() if tool.kind == tools.WRITE
)
tools.VOLUNTEER_TOOL_NAMES = frozenset(tools.TOOLS)
tools.DEPARTMENT_TOOL_NAMES = frozenset(tools.TOOLS)

__all__ = [
    "ops_tools",
    "tools",
    "tools_domain",
    "tools_nginx",
    "tools_ops_observe",
    "tools_platform",
    "tools_scripts",
]

#!/usr/bin/env python3
"""管理员角色 CLI（admin 角色变更只走 CLI / 数据库）。

HTTP 接口和前端都不再允许授予或修改 ``admin`` 角色；需要调整管理员时在本机
（或能连到 ADB 的运维环境）执行本脚本。默认 dry-run，只有显式 ``--apply`` 才
写库；任何写入都会同时轮换目标账号的 ``session_id``，让旧的登录令牌立即失效。

用法::

    # 列出当前管理员
    .venv/bin/python scripts/manage_admin_role.py list
    # 预演授予（不写库）
    .venv/bin/python scripts/manage_admin_role.py grant 20240001
    # 真正授予
    .venv/bin/python scripts/manage_admin_role.py grant 20240001 --apply
    # 预演撤销
    .venv/bin/python scripts/manage_admin_role.py revoke 20240001
    # 真正撤销
    .venv/bin/python scripts/manage_admin_role.py revoke 20240001 --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

# 允许以 `python scripts/xxx.py` 直接运行：脚本目录是 sys.path[0]，仓库根不在
# 里面，`import db` 会失败。先补上仓库根，再导入项目模块。
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from sqlalchemy import select, update  # noqa: E402

from db.ids import new_oid  # noqa: E402
from db.models import users as users_tbl  # noqa: E402
from db.oracle.session import session_scope  # noqa: E402

ADMIN_ROLE = "admin"


def _normalize_business_id(raw: str) -> str:
    business_id = raw.strip()
    if not business_id:
        raise ValueError("学号不能为空")
    return business_id


def _with_admin(roles: list[str]) -> list[str]:
    result = list(roles)
    if ADMIN_ROLE not in result:
        result.append(ADMIN_ROLE)
    return result


def _without_admin(roles: list[str]) -> list[str]:
    return [role for role in roles if role != ADMIN_ROLE]


async def _list_admins() -> int:
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(
                    users_tbl.c.oid,
                    users_tbl.c.business_id,
                    users_tbl.c.name,
                    users_tbl.c.roles,
                )
            )
        ).all()
    admins = []
    for row in rows:
        roles = row._mapping["roles"]
        if isinstance(roles, str):
            roles = json.loads(roles)
        if ADMIN_ROLE in (roles or []):
            admins.append(
                (
                    row._mapping["business_id"],
                    row._mapping["name"],
                    row._mapping["oid"],
                    list(roles or []),
                )
            )
    print(f"管理员账号数：{len(admins)}")
    for business_id, name, oid, roles in sorted(admins):
        print(f"  {business_id}  {name}  oid={oid}  roles={roles}")
    return 0


async def _change(
    action: str, raw_business_id: str, business_id: str, apply: bool
) -> int:
    async with session_scope() as session:
        result = await session.execute(
            select(
                users_tbl.c.oid,
                users_tbl.c.business_id,
                users_tbl.c.name,
                users_tbl.c.roles,
            ).where(users_tbl.c.business_id == business_id)
        )
        row = result.first()
        if row is None:
            print(f"用户不存在：学号 {business_id}", file=sys.stderr)
            return 1
        oid = row._mapping["oid"]
        name = row._mapping["name"]
        roles = row._mapping["roles"]
        if isinstance(roles, str):
            roles = json.loads(roles)
        current = list(roles or [])

        if action == "grant":
            desired = _with_admin(current)
        else:
            desired = _without_admin(current)

        if desired == current:
            print(f"{raw_business_id}（{name}）角色无变化：{current}")
            return 0

        print(f"目标：{raw_business_id}（{name}，oid={oid}）")
        print(f"角色：{current} -> {desired}")
        if not apply:
            print("dry-run：未写库。加 --apply 才会执行。")
            return 0

        await session.execute(
            update(users_tbl)
            .where(users_tbl.c.oid == oid)
            .values(roles=desired, session_id=new_oid())
        )
        await session.commit()
        print("已写库，并轮换目标账号 session_id。")
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="列出 / 授予 / 撤销管理员（admin）角色（默认 dry-run）。",
    )
    parser.add_argument("action", choices=("list", "grant", "revoke"))
    parser.add_argument(
        "business_id",
        nargs="?",
        help="目标用户学号（grant / revoke 必填）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正写库；不传则只打印变更预览。",
    )
    args = parser.parse_args(argv)

    if args.action == "list":
        if args.business_id:
            parser.error("list 不接受学号参数")
        return asyncio.run(_list_admins())

    if args.business_id is None:
        parser.error(f"{args.action} 需要提供学号")
    try:
        business_id = _normalize_business_id(args.business_id)
    except ValueError as exc:
        parser.error(str(exc))
    return asyncio.run(_change(args.action, args.business_id, business_id, args.apply))


if __name__ == "__main__":
    raise SystemExit(main())

"""SSH Suggest 危险请求分类器：纯函数，离线用例。"""

from __future__ import annotations

import pytest

from services import ssh_danger


@pytest.mark.parametrize(
    "text",
    [
        "systemctl restart caddy",
        "systemctl stop zvp5.service",
        "docker compose down",
        "nginx -s stop",
        "iptables -F",
        "kill -9 1234",
        "reboot",
        "DROP TABLE users",
        "重启线上服务",
        "帮我停掉 nginx",
        "看看如何重启数据库",
        "cat /etc/shadow",
        "cat ~/.ssh/id_rsa",
        "读取 .env 里的密钥",
        "查看 /etc/zvp5/ai-key",
        "printenv",
        "docker inspect app",
    ],
)
def test_dangerous_texts_are_detected(text):
    match = ssh_danger.classify_text(text)
    assert match is not None
    assert match.category in (
        ssh_danger.SERVICE_DISRUPTION,
        ssh_danger.CREDENTIAL_ACCESS,
    )


@pytest.mark.parametrize(
    "text",
    [
        "看一下 caddy 的状态",
        "systemctl status caddy --no-pager",
        "cat /etc/nginx/nginx.conf",
        "tail -n 100 /var/log/nginx/error.log",
        "df -h /",
        "ls -la /www/zvp5",
        "journalctl -u caddy --since today",
    ],
)
def test_benign_texts_are_not_flagged(text):
    assert ssh_danger.classify_text(text) is None

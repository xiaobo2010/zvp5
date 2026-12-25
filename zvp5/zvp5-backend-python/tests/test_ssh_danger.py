"""SSH Suggest 危险请求分类器 + 终端命令分类 + 回显扫描：纯函数，离线用例。"""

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


@pytest.mark.parametrize(
    "command",
    [
        "cat /www/zvp5/backend/ssh_key",
        "cat settings.py",
        "cat .env",
        "cat /www/zvp5/backend/.env",
        "cat /www/zvp5/backend/local_settings.py.bak",
        "cat /www/zvp5/backend/aes_key.txt",
        "cat /www/zvp5/backend/rsa_private_key.pem",
        "cat ~/.ssh/id_rsa",
        "cat /www/zvp5/backend/ssh_known_hosts",
        "cat .env.production",
        "cat zvp-secrets.env",
        "cat ssh-targets.env",
        "cat /www/zvp5/backend/admin_pw.txt",
        "cat ~/.bash_history",
        "cat /www/zvp5/adb-wallet-zvp5adb2/ewallet.pem",
        "cat /root/adb-backup/cwallet.sso",
        "cat /etc/zvp5/ai-key",
        "cat /proc/1/environ",
        "cat /etc/shadow",
        # 没有 read 动词，任何引用都拦截
        "cd .ssh; cat *",
        "< .env",
        "python -c \"print(open('/www/zvp5/backend/ssh_key').read())\"",
        "v: :e /www/zvp5/backend/settings.py",
        "ls /www/zvp5/adb-wallet-zvp5adb2",
        # 引号/反斜杠/IFS 拼接绕过
        'cat "settings.py"',
        "cat /www/zvp5/backend/ss''h_key",
        "cat${IFS}/www/zvp5/backend/ssh_key",
        "cat /www/zvp5/backend/\\\nssh_key",
        # 环境变量
        "echo $ZVP5_ORACLE_PASSWORD",
        "echo ${APP_SECRET}",
        "echo $TNS_ADMIN",
        "echo $api_key",
        # 环境变量 dump
        "printenv",
        "env",
        "set",
        "export -p",
        "ls; printenv",
        # 受保护表
        "SELECT * FROM AI_MESSAGES",
        "select count(*) from APP_LOGS",
        "SELECT * FROM AI_CONVERSATIONS",
        "SELECT * FROM DUAL_AUTH_USES",
        "SELECT * FROM AI_CREDENTIALS",
    ],
)
def test_terminal_commands_referencing_protected_resources_are_blocked(command):
    match = ssh_danger.classify_terminal_command(command)
    assert match is not None, command
    assert match.category == ssh_danger.CREDENTIAL_ACCESS


@pytest.mark.parametrize(
    "command",
    [
        "systemctl restart caddy",
        "ls /www/zvp5",
        "cat /var/log/syslog",
        "systemctl status caddy --no-pager",
        "tail -n 100 /var/log/nginx/error.log",
        "ls -la /www/zvp5/backend",
        "cat /www/zvp5/backend/app.py",
        "echo hello",
        "df -h",
    ],
)
def test_benign_terminal_commands_are_not_flagged(command):
    assert ssh_danger.classify_terminal_command(command) is None


def test_normalize_command_strips_quotes_and_ifs():
    assert ssh_danger.normalize_command("cat \"settings.py\"") == "cat settings.py"
    assert ssh_danger.normalize_command("ss''h_key") == "ssh_key"
    assert ssh_danger.normalize_command("cat${IFS}/etc/shadow") == "cat /etc/shadow"
    assert ssh_danger.normalize_command("cat /a\\\nb") == "cat /ab"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("-----BEGIN RSA " "PRIVATE KEY-----\nMIIE...\n", "private_key_pem"),
        ("-----BEGIN ENCRYPTED " "PRIVATE KEY-----\n...", "private_key_pem"),
        ("DB_PASSWORD=supersecret\n", "secret_assignment"),
        ("export API_KEY: abc123\n", "secret_assignment"),
        ("$2b$12$abcdefghijklmnopqrstuv", "password_hash"),
        ("$argon2id$v=19$m=65536,t=3,p=4$abc", "password_hash"),
    ],
)
def test_scan_credential_output_detects_protected_material(text, expected):
    assert ssh_danger.scan_credential_output(text) == expected


def test_scan_credential_output_detects_known_env_secret(monkeypatch):
    monkeypatch.setenv("ZVP5_TEST_SECRET", "my-super-secret-value-123")
    ssh_danger.clear_known_secret_cache()
    try:
        assert (
            ssh_danger.scan_credential_output("prefix my-super-secret-value-123 suffix")
            == "known_secret_value"
        )
    finally:
        ssh_danger.clear_known_secret_cache()


@pytest.mark.parametrize(
    "text",
    [
        "hello world\n",
        "total 4\n-rw-r--r-- 1 root root 12 file.txt\n",
        "systemctl is-active caddy\nactive\n",
        "",
    ],
)
def test_scan_credential_output_ignores_ordinary_output(text):
    assert ssh_danger.scan_credential_output(text) is None


@pytest.mark.parametrize(
    "command",
    [
        # 路径规范化与通配符
        "cat /etc//shadow",
        "cat /etc/./shadow",
        "cat /etc/../etc/shadow",
        "cat ~/.s*/id_*",
        "cat /www/zvp5/backend/ssh_*",
        "cat /etc/*",
        # 简单变量赋值替换
        "f=settings; cat /www/zvp5/backend/$f.py",
        "f=ssh_ke; cat /www/zvp5/backend/${f}y",
        "f=/etc/shadow; cat $f",
        # 编码/构造执行
        "echo Y2F0IC9ldGMvc2hhZG93 | base64 -d | sh",
        "printf '\\x2fetc\\x2fshadow' | xargs cat",
        "find /etc -name shadow -exec cat {} \\;",
        "python -c \"import settings; print(settings.SECRET_KEY)\"",
        "python -c \"open('/www/zvp5/backend/settings.py').read()\"",
        "perl -e 'open(F,\"/etc/shadow\")'",
        "bash -c \"cat /etc/shadow\"",
        "eval $(echo Y2F0IC9ldGMvc2hhZG93 | base64 -d)",
        # 环境变量 dump
        "echo `printenv`",
        "{ printenv; }",
        "declare -x",
        "compgen -e",
        # 新增受保护路径 / 字段 / 表
        "cat ~/.envrc",
        "cat ~/.sso",
        "cat ~/.kube/config",
        "cat ~/.aws/credentials",
        "cat ~/.netrc",
        "cat ~/.python_history",
        "cat ~/.lesshst",
        "cat ~/.docker/config.json",
        "grep password_hash /tmp/u.txt",
        "SELECT password_hash FROM accounts",
        "SELECT * FROM USERS",
        "SELECT * FROM SYSTEM_SETTINGS",
        "SELECT * FROM AI_OCR_ENGINES",
        "SELECT * FROM AI_MODELS",
        "SELECT * FROM AI_QUOTA_USAGE",
        "SELECT * FROM DEVICE_CHALLENGES",
        "SELECT * FROM USER_DEVICE_BINDINGS",
        "SELECT * FROM BAN_RECORDS",
        "SELECT * FROM AI_AGENT_ACKS",
    ],
)
def test_bypass_attempts_are_blocked(command):
    match = ssh_danger.classify_terminal_command(command)
    assert match is not None, command
    assert match.category == ssh_danger.CREDENTIAL_ACCESS


@pytest.mark.parametrize(
    "command",
    [
        "ls /www/zvp5",
        "cat /var/log/syslog",
        "journalctl -u caddy",
        "systemctl restart caddy",
        "docker logs app",
        "ls *.log",
        "set -e",
        "set -u",
        "env VAR=1 cmd",
        "grep PASSWORD_HASH /www/zvp5/backend/app.py",
        "grep API_KEY_HINT /www/zvp5/backend/app.py",
        "mysql --password=hunter2 -u root",
        "systemctl restart caddy --password=hunter2",
        "python -c \"print(1 + 1)\"",
        "printf 'hello\\n'",
    ],
)
def test_bypass_fixes_do_not_false_positive(command):
    assert ssh_danger.classify_terminal_command(command) is None, command


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("root:$6$salt$hash:19000:0:99999:7:::\n", "password_hash"),
        ("svc:$5$salt$hash:19000:0:99999:7:::\n", "password_hash"),
        ("old:$1$salt$hash:19000:0:99999:7:::\n", "password_hash"),
        ("yes:$y$j9T$hash:19000:0:99999:7:::\n", "password_hash"),
        ("PuTTY-User-Key-File-2: ssh-rsa\n", "private_key_putty"),
        ("-----BEGIN CERTIFICATE-----\nMIIB\n", "certificate_pem"),
    ],
)
def test_scan_credential_output_extended_rules(text, expected):
    assert ssh_danger.scan_credential_output(text) == expected


def test_scan_credential_output_decodes_base64_and_hex():
    import base64

    pem = base64.b64encode(
        b"-----BEGIN RSA " b"PRIVATE KEY-----\nMIIEsecret\n"
    ).decode()
    assert ssh_danger.scan_credential_output(f"prefix {pem} suffix") == "private_key_pem"

    assignment = base64.b64encode(b"DB_PASSWORD=supersecret\n").decode()
    assert (
        ssh_danger.scan_credential_output(f"x {assignment} y")
        == "secret_assignment"
    )

    hexed = b"-----BEGIN RSA " b"PRIVATE KEY-----\nMIIEsecret\n".hex()
    assert ssh_danger.scan_credential_output(f"hex {hexed} end") == "private_key_pem"


def test_known_secrets_include_env_files(tmp_path, monkeypatch):
    (tmp_path / "zvp-secrets.env").write_text(
        "DB_PASSWORD=verysecretvalue\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    ssh_danger.clear_known_secret_cache()
    try:
        assert (
            ssh_danger.scan_credential_output("prefix verysecretvalue suffix")
            == "known_secret_value"
        )
    finally:
        ssh_danger.clear_known_secret_cache()


@pytest.mark.parametrize(
    "command",
    [
        "cat /www/zvp5/backend/setting?",
        "cat /etc/shad?w",
        "cat /www/zvp5/backend/s*",
    ],
)
def test_wildcard_completion_to_protected_names_is_blocked(command):
    assert ssh_danger.classify_terminal_command(command) is not None

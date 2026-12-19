"""受限 root helper (``zvp5/deployment/nginx-ip-ban/zvp5-nginx-ip-ban``) 隔离测试。

全部在 ``tmp_path`` 内使用假 ``nginx`` 可执行脚本运行，绝不触碰真实 ``/etc/nginx``
或任何系统服务。覆盖：
- 原子写与托管文件头
- 单 IPv4/IPv6 校验与 CIDR/主机名/端口/空白/注入字符拒绝
- loopback / private / unspecified / multicast / link-local / reserved / CGNAT / 配置 protected_ips 拒绝
- ``add`` 在 ``protected_ips`` 缺少额外非 loopback/内网条目时 fail-closed；``remove`` 只做语法规范化，
  事后加入保护名单或属于内网的地址仍可解封
- ``nginx -t`` 失败回滚且不执行 reload；reload 失败回滚后重新 ``nginx -t``，
  result 区分 ``disk_rollback`` / ``runtime_state``，原始输出只进 journal
- 幂等 add / remove
- 并发 ``flock`` 串行化
- ``list`` 不泄露配置路径、命令、protected_ips 或 nginx.conf 内容
- 请求大小/属主/未知字段/符号链接/禁用 target/缺失 include 拒绝且写 failed result
- result 写失败时保留 inbox，重试后仍能补写 result（迟到执行）
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path
from uuid import uuid4

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER_PATH = REPO_ROOT / "deployment" / "nginx-ip-ban" / "zvp5-nginx-ip-ban"


def _load_helper():
    loader = importlib.machinery.SourceFileLoader("zvp5_nginx_ip_ban_helper", str(HELPER_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # 别在 deployment/ 下留 __pycache__：helper 是部署资产，测试只借它执行。
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


helper = _load_helper()


def _make_fake_nginx(
    tmp_path: Path,
    *,
    test_rc: int = 0,
    reload_rc: int = 0,
    rollback_test_rc: int = 0,
) -> tuple[Path, Path]:
    log_file = tmp_path / "nginx_calls.log"
    counter_file = tmp_path / "nginx_test_count"
    script = tmp_path / "fake-nginx"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys, pathlib\n"
        f"log = pathlib.Path({str(log_file)!r})\n"
        f"counter = pathlib.Path({str(counter_file)!r})\n"
        "args = sys.argv[1:]\n"
        "with log.open('a', encoding='utf-8') as f:\n"
        "    f.write(' '.join(args) + '\\n')\n"
        "if '-t' in args:\n"
        "    n = int(counter.read_text()) if counter.exists() else 0\n"
        "    counter.write_text(str(n + 1))\n"
        f"    rc = {test_rc} if n == 0 else {rollback_test_rc}\n"
        "    sys.stderr.write('nginx -t fake output rc=%d\\n' % rc)\n"
        "    sys.exit(rc)\n"
        "if '-s' in args and 'reload' in args:\n"
        f"    sys.stderr.write('nginx reload fake output\\n')\n"
        f"    sys.exit({reload_rc})\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script, log_file


def _setup_env(
    tmp_path: Path,
    *,
    test_rc: int = 0,
    reload_rc: int = 0,
    rollback_test_rc: int = 0,
    protected_ips: list[str] | None = None,
    normal_enabled: bool = True,
    edge_enabled: bool = False,
    include_present: bool = True,
    require_include: bool = True,
    allowed_uids: list[int] | None = None,
    max_entries: int = 2000,
) -> dict[str, Path]:
    state_dir = tmp_path / "state"
    inbox_dir = state_dir / "inbox"
    results_dir = state_dir / "results"
    locks_dir = state_dir / "locks"
    inbox_dir.mkdir(parents=True)
    results_dir.mkdir(parents=True)
    locks_dir.mkdir(parents=True)

    etc_nginx = tmp_path / "etc_nginx"
    snippets_dir = etc_nginx / "snippets"
    snippets_dir.mkdir(parents=True)
    deny_normal = snippets_dir / "zvp5-ip-ban.conf"
    deny_edge = tmp_path / "etc_edge" / "snippets" / "zvp5-ip-ban.conf"
    deny_edge.parent.mkdir(parents=True)

    nginx_conf = etc_nginx / "nginx.conf"
    if include_present:
        nginx_conf.write_text(
            f"http {{\n    include {deny_normal};\n    # secret_upstream=10.9.8.7\n}}\n",
            encoding="utf-8",
        )
    else:
        nginx_conf.write_text("http {\n    # no ban snippet\n}\n", encoding="utf-8")

    edge_conf = tmp_path / "etc_edge" / "nginx.conf"
    edge_conf.write_text(f"http {{\n    include {deny_edge};\n}}\n", encoding="utf-8")

    fake_nginx, calls_log = _make_fake_nginx(
        tmp_path, test_rc=test_rc, reload_rc=reload_rc, rollback_test_rc=rollback_test_rc
    )

    prot = protected_ips if protected_ips is not None else ["127.0.0.1", "::1", "8.8.4.4", "2001:4860:4860::8844"]
    uids = allowed_uids if allowed_uids is not None else [os.getuid()]

    cfg_path = tmp_path / "nginx-ip-ban.toml"
    cfg_path.write_text(
        f"""
[global]
state_dir = {json.dumps(str(state_dir))}
allowed_request_uids = {json.dumps(uids)}
protected_ips = {json.dumps(prot)}
max_entries = {max_entries}

[targets.normal]
enabled = {"true" if normal_enabled else "false"}
deny_file = {json.dumps(str(deny_normal))}
test_cmd = [{json.dumps(str(fake_nginx))}, "-t"]
reload_cmd = [{json.dumps(str(fake_nginx))}, "-g", "daemon on; master_process on;", "-s", "reload"]
include_check_files = [{json.dumps(str(nginx_conf))}]
require_include = {"true" if require_include else "false"}
cmd_timeout_seconds = 5

[targets.edge]
enabled = {"true" if edge_enabled else "false"}
deny_file = {json.dumps(str(deny_edge))}
test_cmd = [{json.dumps(str(fake_nginx))}, "-t", "-c", {json.dumps(str(edge_conf))}]
reload_cmd = [{json.dumps(str(fake_nginx))}, "-c", {json.dumps(str(edge_conf))}, "-s", "reload"]
include_check_files = [{json.dumps(str(edge_conf))}]
require_include = {"true" if require_include else "false"}
cmd_timeout_seconds = 5
""",
        encoding="utf-8",
    )
    cfg_path.chmod(0o644)
    return {
        "cfg": cfg_path,
        "state_dir": state_dir,
        "inbox": inbox_dir,
        "results": results_dir,
        "deny_normal": deny_normal,
        "deny_edge": deny_edge,
        "calls_log": calls_log,
        "nginx_conf": nginx_conf,
    }


def _enqueue(inbox: Path, payload: dict, *, request_id: str | None = None) -> tuple[str, Path]:
    req_id = request_id or str(payload.get("request_id") or uuid4().hex)
    req_path = inbox / f"{req_id}.json"
    req_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return req_id, req_path


def _run_helper(cfg_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HELPER_PATH), "--config", str(cfg_path), "--process-inbox"],
        capture_output=True,
        text=True,
        check=False,
    )


def _read_result(results_dir: Path, req_id: str) -> dict:
    path = results_dir / f"{req_id}.json"
    assert path.is_file()
    return json.loads(path.read_text(encoding="utf-8"))


def test_add_list_remove_roundtrip_ipv4_and_ipv6_via_subprocess(tmp_path: Path) -> None:
    env = _setup_env(tmp_path)

    # 添加 IPv4
    req1 = uuid4().hex
    _enqueue(
        env["inbox"],
        {
            "request_id": req1,
            "action": "add",
            "target": "normal",
            "ip": "8.8.8.8",
            "reason": "abuse probe",
            "actor_oid": "admin01",
        },
        request_id=req1,
    )
    # 添加未规范化 IPv6（应规范化为 2001:4860:4860::8888）
    req2 = uuid4().hex
    _enqueue(
        env["inbox"],
        {
            "request_id": req2,
            "action": "add",
            "target": "normal",
            "ip": "2001:4860:4860:0000:0000:0000:0000:8888",
            "reason": "ipv6 flood",
            "actor_oid": "admin01",
        },
        request_id=req2,
    )

    proc = _run_helper(env["cfg"])
    assert proc.returncode == 0, proc.stderr

    # inbox 已被清空，不留 .tmp
    assert list(env["inbox"].iterdir()) == []
    res1 = _read_result(env["results"], req1)
    res2 = _read_result(env["results"], req2)
    assert res1["status"] == "ok" and res1["changed"] is True
    assert res2["status"] == "ok" and res2["ip"] == "2001:4860:4860::8888"

    content = env["deny_normal"].read_text(encoding="utf-8")
    assert content.startswith(helper.MANAGED_HEADER)
    assert "deny 8.8.8.8;" in content
    assert "deny 2001:4860:4860::8888;" in content
    assert list(env["deny_normal"].parent.glob("*.tmp.*")) == []

    # nginx -t 与 reload 被调用
    calls = env["calls_log"].read_text(encoding="utf-8").splitlines()
    assert "-t" in calls
    assert "-g daemon on; master_process on; -s reload" in calls

    # list 不泄露敏感信息
    req3 = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req3, "action": "list"}, request_id=req3)
    assert _run_helper(env["cfg"]).returncode == 0
    res3 = _read_result(env["results"], req3)
    assert res3["status"] == "ok"
    assert res3["target"] == "normal"
    assert res3["available_targets"] == ["normal"]
    assert res3["count"] == 2
    assert [e["ip"] for e in res3["entries"]] == ["8.8.8.8", "2001:4860:4860::8888"]
    serialized = json.dumps(res3)
    assert "8.8.4.4" not in serialized  # protected_ips 不泄露
    assert "secret_upstream" not in serialized  # nginx.conf 内容不泄露
    assert str(env["deny_normal"]) not in serialized  # 路径不泄露
    assert "fake-nginx" not in serialized  # 命令不泄露

    # remove IPv4
    req4 = uuid4().hex
    _enqueue(
        env["inbox"],
        {"request_id": req4, "action": "remove", "target": "normal", "ip": "8.8.8.8"},
        request_id=req4,
    )
    assert _run_helper(env["cfg"]).returncode == 0
    res4 = _read_result(env["results"], req4)
    assert res4["status"] == "ok" and res4["changed"] is True and res4["count"] == 1
    assert "deny 8.8.8.8;" not in env["deny_normal"].read_text(encoding="utf-8")


def test_idempotent_add_and_remove_do_not_reload(tmp_path: Path) -> None:
    env = _setup_env(tmp_path)

    req1 = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req1, "action": "add", "target": "normal", "ip": "1.1.1.1"}, request_id=req1)
    assert _run_helper(env["cfg"]).returncode == 0
    env["calls_log"].unlink()

    # 重复封禁
    req2 = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req2, "action": "add", "target": "normal", "ip": "1.1.1.1"}, request_id=req2)
    assert _run_helper(env["cfg"]).returncode == 0
    res2 = _read_result(env["results"], req2)
    assert res2["status"] == "ok"
    assert res2["changed"] is False
    assert res2["already_banned"] is True
    assert not env["calls_log"].exists()

    # 解封不存在的 IP
    req3 = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req3, "action": "remove", "target": "normal", "ip": "9.9.9.9"}, request_id=req3)
    assert _run_helper(env["cfg"]).returncode == 0
    res3 = _read_result(env["results"], req3)
    assert res3["status"] == "ok"
    assert res3["changed"] is False
    assert res3["not_found"] is True
    assert not env["calls_log"].exists()


def test_nginx_test_failure_rolls_back_and_skips_reload(tmp_path: Path) -> None:
    env = _setup_env(tmp_path, test_rc=1)
    original = "# Managed by zvp5-nginx-ip-ban. DO NOT EDIT MANUALLY.\n# Target: normal\n# Entries: 1\ndeny 1.1.1.1;\n"
    env["deny_normal"].write_text(original, encoding="utf-8")

    req = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req, "action": "add", "target": "normal", "ip": "8.8.8.8"}, request_id=req)
    proc = _run_helper(env["cfg"])
    assert proc.returncode == 0

    res = _read_result(env["results"], req)
    assert res["status"] == "failed"
    assert res["error_code"] == "NGINX_TEST_FAILED"
    assert "rolled back" in res["error"]
    assert res["test_exit"] == 1
    assert res["disk_rollback"] == "restored"
    assert res["runtime_state"] == "unchanged"
    # 详细 nginx 输出只进 journal（service stderr），不进 result
    assert "test_output" not in res
    assert "nginx -t fake output" in proc.stderr
    # 原文件精确恢复
    assert env["deny_normal"].read_text(encoding="utf-8") == original
    # 绝不执行 reload
    calls = env["calls_log"].read_text(encoding="utf-8")
    assert "-t" in calls
    assert "reload" not in calls


def test_nginx_test_failure_removes_newly_created_deny_file(tmp_path: Path) -> None:
    env = _setup_env(tmp_path, test_rc=1)
    assert not env["deny_normal"].exists()

    req = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req, "action": "add", "target": "normal", "ip": "8.8.8.8"}, request_id=req)
    _run_helper(env["cfg"])

    res = _read_result(env["results"], req)
    assert res["status"] == "failed"
    assert res["error_code"] == "NGINX_TEST_FAILED"
    assert not env["deny_normal"].exists()


def test_nginx_reload_failure_rolls_back_and_rechecks_disk(tmp_path: Path) -> None:
    env = _setup_env(tmp_path, test_rc=0, reload_rc=1, rollback_test_rc=0)
    original = "# Managed by zvp5-nginx-ip-ban. DO NOT EDIT MANUALLY.\n# Target: normal\n# Entries: 0\n"
    env["deny_normal"].write_text(original, encoding="utf-8")

    req = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req, "action": "add", "target": "normal", "ip": "8.8.8.8"}, request_id=req)
    proc = _run_helper(env["cfg"])

    res = _read_result(env["results"], req)
    assert res["status"] == "failed"
    assert res["error_code"] == "NGINX_RELOAD_FAILED"
    # 磁盘已回滚，运行态未确认：不误报为完全恢复
    assert res["disk_rollback"] == "restored"
    assert res["runtime_state"] == "unknown"
    assert res["rollback_test_exit"] == 0
    assert "runtime state unconfirmed" in res["error"]
    assert "reload_output" not in res
    assert "nginx reload fake output" in proc.stderr
    assert env["deny_normal"].read_text(encoding="utf-8") == original
    # 回滚后又执行了一次 nginx -t
    calls = env["calls_log"].read_text(encoding="utf-8").splitlines()
    assert sum(1 for line in calls if "-t" in line) == 2
    assert sum(1 for line in calls if "reload" in line) == 1


def test_reload_failure_with_failing_rollback_test_reports_manual_repair(tmp_path: Path) -> None:
    env = _setup_env(tmp_path, test_rc=0, reload_rc=1, rollback_test_rc=1)
    original = "# Managed by zvp5-nginx-ip-ban. DO NOT EDIT MANUALLY.\n# Target: normal\n# Entries: 0\n"
    env["deny_normal"].write_text(original, encoding="utf-8")

    req = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req, "action": "add", "target": "normal", "ip": "8.8.8.8"}, request_id=req)
    _run_helper(env["cfg"])

    res = _read_result(env["results"], req)
    assert res["status"] == "failed"
    assert res["error_code"] == "ROLLBACK_TEST_FAILED"
    assert res["disk_rollback"] == "restored"
    assert res["rollback_test_exit"] == 1
    assert "manual repair" in res["error"]
    assert env["deny_normal"].read_text(encoding="utf-8") == original


def test_disk_rollback_failure_is_reported_distinctly(tmp_path: Path, monkeypatch) -> None:
    env = _setup_env(tmp_path, test_rc=0, reload_rc=1)
    original = "# Managed by zvp5-nginx-ip-ban. DO NOT EDIT MANUALLY.\n# Target: normal\n# Entries: 0\n"
    env["deny_normal"].write_text(original, encoding="utf-8")
    cfg = helper.load_config(env["cfg"])

    monkeypatch.setattr(helper, "_rollback_deny_file", lambda path, orig: False)

    req = {
        "request_id": "c" * 32,
        "action": "add",
        "target": "normal",
        "available_targets": ["normal"],
        "ip": "8.8.8.8",
        "reason": "",
        "actor_oid": "admin01",
    }
    with pytest.raises(helper.HelperError) as exc_info:
        helper._execute_request(req, cfg)
    assert exc_info.value.code == "ROLLBACK_FAILED"
    assert exc_info.value.details["disk_rollback"] == "failed"
    assert exc_info.value.details["runtime_state"] == "unknown"
    assert "manual repair" in exc_info.value.message


@pytest.mark.parametrize(
    "bad_ip",
    [
        "1.2.3.0/24",
        "2001:4860::/32",
        "evil.example.com",
        "8.8.8.8:80",
        "[2001:4860:4860::8888]:443",
        " 8.8.8.8",
        "8.8.8.8 ",
        "8.8.8.8\nallow all;",
        "8.8.8.8;allow all;",
        "fe80::1%eth0",
        "",
        "127.0.0.1",
        "127.0.1.1",
        "::1",
        "::ffff:127.0.0.1",
        "10.0.0.1",
        "172.16.0.5",
        "192.168.1.1",
        "::ffff:10.0.0.1",
        "fc00::1",
        "fd00::1",
        "0.0.0.0",
        "::",
        "224.0.0.1",
        "ff02::1",
        "169.254.169.254",
        "fe80::1",
        "100.64.0.1",
        "240.0.0.1",
        "8.8.4.4",
        "::ffff:8.8.4.4",
        "2001:4860:4860::8844",
    ],
)
def test_rejects_invalid_and_protected_ips(tmp_path: Path, bad_ip: str) -> None:
    env = _setup_env(tmp_path)
    req = uuid4().hex
    _enqueue(
        env["inbox"],
        {"request_id": req, "action": "add", "target": "normal", "ip": bad_ip},
        request_id=req,
    )
    _run_helper(env["cfg"])

    res = _read_result(env["results"], req)
    assert res["status"] == "failed", bad_ip
    assert res["error_code"] in {"BAD_IP", "PROTECTED_IP"}, (bad_ip, res)
    assert not env["deny_normal"].exists()
    assert not env["calls_log"].exists()


def test_rejects_bad_target_path_injection_and_disabled_target(tmp_path: Path) -> None:
    env = _setup_env(tmp_path, edge_enabled=False)

    for bad_target in ("../etc/passwd", "/etc/nginx", "bt", "edge", ""):
        req = uuid4().hex
        _enqueue(
            env["inbox"],
            {"request_id": req, "action": "add", "target": bad_target, "ip": "8.8.8.8"},
            request_id=req,
        )
        _run_helper(env["cfg"])
        res = _read_result(env["results"], req)
        assert res["status"] == "failed"
        assert res["error_code"] in {"UNKNOWN_TARGET", "TARGET_DISABLED"}
        assert not env["deny_normal"].exists()
        assert not env["calls_log"].exists()


def test_rejects_bad_schema_size_owner_symlink_and_missing_include(tmp_path: Path) -> None:
    # 1. 未知字段 + request_id 不匹配
    env = _setup_env(tmp_path)
    req1 = uuid4().hex
    _enqueue(
        env["inbox"],
        {"request_id": req1, "action": "add", "target": "normal", "ip": "8.8.8.8", "extra_cmd": "rm -rf /"},
        request_id=req1,
    )
    _run_helper(env["cfg"])
    assert _read_result(env["results"], req1)["error_code"] == "BAD_REQUEST_SCHEMA"

    req2 = uuid4().hex
    _enqueue(
        env["inbox"],
        {"request_id": "a" * 32, "action": "add", "target": "normal", "ip": "8.8.8.8"},
        request_id=req2,
    )
    _run_helper(env["cfg"])
    assert _read_result(env["results"], req2)["error_code"] == "BAD_REQUEST_SCHEMA"

    # 2. 超大请求
    req3 = uuid4().hex
    (env["inbox"] / f"{req3}.json").write_text("{" + " " * 9000 + "}", encoding="utf-8")
    _run_helper(env["cfg"])
    assert _read_result(env["results"], req3)["error_code"] == "BAD_REQUEST_SIZE"

    # 3. 符号链接请求
    target_outside = tmp_path / "outside.json"
    target_outside.write_text(
        json.dumps({"request_id": "b" * 32, "action": "list"}),
        encoding="utf-8",
    )
    req4 = "b" * 32
    (env["inbox"] / f"{req4}.json").symlink_to(target_outside)
    _run_helper(env["cfg"])
    assert _read_result(env["results"], req4)["error_code"] == "BAD_REQUEST_FILE"
    assert not (env["inbox"] / f"{req4}.json").exists()

    # 4. 缺失 include 时拒绝执行写操作
    env_no_inc = _setup_env(tmp_path / "noinc", include_present=False, require_include=True)
    req5 = uuid4().hex
    _enqueue(
        env_no_inc["inbox"],
        {"request_id": req5, "action": "add", "target": "normal", "ip": "8.8.8.8"},
        request_id=req5,
    )
    _run_helper(env_no_inc["cfg"])
    assert _read_result(env_no_inc["results"], req5)["error_code"] == "INCLUDE_MISSING"
    assert not env_no_inc["deny_normal"].exists()

    # 5. 非法属主（uid 不在 allowed_request_uids）
    env_bad_uid = _setup_env(tmp_path / "baduid", allowed_uids=[999999])
    req6 = uuid4().hex
    _enqueue(
        env_bad_uid["inbox"],
        {"request_id": req6, "action": "list"},
        request_id=req6,
    )
    _run_helper(env_bad_uid["cfg"])
    assert _read_result(env_bad_uid["results"], req6)["error_code"] == "BAD_REQUEST_OWNER"


def test_refuses_to_overwrite_unmanaged_deny_file(tmp_path: Path) -> None:
    env = _setup_env(tmp_path)
    env["deny_normal"].write_text("server_name example.com;\n", encoding="utf-8")
    req = uuid4().hex
    _enqueue(
        env["inbox"],
        {"request_id": req, "action": "add", "target": "normal", "ip": "8.8.8.8"},
        request_id=req,
    )
    _run_helper(env["cfg"])
    res = _read_result(env["results"], req)
    assert res["status"] == "failed"
    assert res["error_code"] == "UNMANAGED_DENY_FILE"
    assert env["deny_normal"].read_text(encoding="utf-8") == "server_name example.com;\n"


def test_concurrent_flock_serializes_target_updates(tmp_path: Path) -> None:
    env = _setup_env(tmp_path)
    cfg = helper.load_config(env["cfg"])

    ips = [f"1.1.1.{i}" for i in range(1, 7)]
    reqs = []
    for ip in ips:
        req_id = uuid4().hex
        _, path = _enqueue(
            env["inbox"],
            {"request_id": req_id, "action": "add", "target": "normal", "ip": ip},
            request_id=req_id,
        )
        reqs.append((req_id, path))

    barrier = threading.Barrier(len(reqs))
    errors: list[BaseException] = []

    def worker(req_id: str, path: Path) -> None:
        try:
            barrier.wait(timeout=5)
            ok = helper.process_single_file(path, req_id, cfg)
            assert ok is True
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(req_id, path)) for req_id, path in reqs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert not errors
    final_text = env["deny_normal"].read_text(encoding="utf-8")
    for ip in ips:
        assert f"deny {ip};" in final_text


def test_add_requires_extra_protected_ip_but_list_and_remove_still_work(tmp_path: Path) -> None:
    env = _setup_env(tmp_path, protected_ips=["127.0.0.1", "::1"])
    env["deny_normal"].write_text(
        helper.MANAGED_HEADER + "\n# Target: normal\n# Entries: 2\ndeny 8.8.4.4;\ndeny 10.0.0.5;\n",
        encoding="utf-8",
    )

    # 1. 只有 loopback 保护名单时，add 必须 fail-closed
    req1 = uuid4().hex
    _enqueue(
        env["inbox"],
        {"request_id": req1, "action": "add", "target": "normal", "ip": "8.8.8.8"},
        request_id=req1,
    )
    _run_helper(env["cfg"])
    res1 = _read_result(env["results"], req1)
    assert res1["status"] == "failed"
    assert res1["error_code"] == "PROTECTED_IPS_UNCONFIGURED"
    assert not env["calls_log"].exists()
    assert "deny 8.8.8.8;" not in env["deny_normal"].read_text(encoding="utf-8")

    # 2. list 仍可用
    req2 = uuid4().hex
    _enqueue(env["inbox"], {"request_id": req2, "action": "list"}, request_id=req2)
    _run_helper(env["cfg"])
    assert _read_result(env["results"], req2)["count"] == 2

    # 3. remove 只做语法规范化：保护名单地址与内网地址都能解封
    for idx, ip in enumerate(("8.8.4.4", "10.0.0.5"), start=3):
        req = uuid4().hex
        _enqueue(
            env["inbox"],
            {"request_id": req, "action": "remove", "target": "normal", "ip": ip},
            request_id=req,
        )
        _run_helper(env["cfg"])
        res = _read_result(env["results"], req)
        assert res["status"] == "ok", (idx, ip, res)
        assert res["changed"] is True
        assert f"deny {ip};" not in env["deny_normal"].read_text(encoding="utf-8")


def test_check_config_reports_protected_ips_readiness(tmp_path: Path) -> None:
    env = _setup_env(tmp_path / "ready")
    proc = subprocess.run(
        [sys.executable, str(HELPER_PATH), "--config", str(env["cfg"]), "--check-config"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["protected_ips_ready"] is True
    assert data["targets"]["normal"]["enabled"] is True
    assert data["targets"]["edge"]["enabled"] is False

    env2 = _setup_env(tmp_path / "notready", protected_ips=["127.0.0.1", "::1"])
    proc2 = subprocess.run(
        [sys.executable, str(HELPER_PATH), "--config", str(env2["cfg"]), "--check-config"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc2.returncode == 0, proc2.stderr
    assert json.loads(proc2.stdout)["protected_ips_ready"] is False


def test_result_write_failure_keeps_inbox_then_retry_completes(tmp_path: Path, monkeypatch) -> None:
    env = _setup_env(tmp_path)
    cfg = helper.load_config(env["cfg"])
    monkeypatch.setattr(helper, "WRITE_RETRY_DELAY_SECONDS", 0)

    req = uuid4().hex
    _, path = _enqueue(
        env["inbox"],
        {"request_id": req, "action": "add", "target": "normal", "ip": "8.8.8.8"},
        request_id=req,
    )
    real_write = helper._write_result
    calls = {"remaining_failures": 1}

    def flaky_write(config, request_id, payload):
        if calls["remaining_failures"] > 0:
            calls["remaining_failures"] -= 1
            raise helper.HelperError("STATE_DIR_ERROR", "simulated results dir failure")
        return real_write(config, request_id, payload)

    monkeypatch.setattr(helper, "_write_result", flaky_write)

    processed = helper.process_inbox(cfg)
    assert processed >= 2
    assert not path.exists()
    assert list(env["inbox"].iterdir()) == []
    res = _read_result(env["results"], req)
    assert res["status"] == "ok"
    # 第一次执行已写入 deny；重试命中幂等分支
    assert res["already_banned"] is True
    assert "deny 8.8.8.8;" in env["deny_normal"].read_text(encoding="utf-8")


def test_result_write_failure_never_deletes_inbox(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    env = _setup_env(tmp_path)
    cfg = helper.load_config(env["cfg"])
    monkeypatch.setattr(helper, "WRITE_RETRY_DELAY_SECONDS", 0)

    req = uuid4().hex
    _, path = _enqueue(
        env["inbox"],
        {"request_id": req, "action": "add", "target": "normal", "ip": "8.8.8.8"},
        request_id=req,
    )

    def always_fail(config, request_id, payload):
        raise OSError("simulated disk full")

    monkeypatch.setattr(helper, "_write_result", always_fail)

    helper.process_inbox(cfg)
    # deny 已改但结果写失败：请求必须留在 inbox 里，等待补写
    assert path.exists()
    assert not (env["results"] / f"{req}.json").exists()
    assert "deny 8.8.8.8;" in env["deny_normal"].read_text(encoding="utf-8")
    # journal 必须明确「并非全成功」，并给出 reset-failed 恢复路径
    err = capsys.readouterr().err
    assert "NOT fully successful" in err
    assert req in err
    assert "reset-failed" in err


def test_protected_ips_ready_requires_global_entry(tmp_path: Path) -> None:
    # CGNAT 100.64.0.0/10 不是 is_global，不能算作有效保护
    env = _setup_env(
        tmp_path / "cgnat", protected_ips=["127.0.0.1", "::1", "100.64.0.0/10"]
    )
    assert helper.load_config(env["cfg"]).protected_ips_ready is False

    env2 = _setup_env(
        tmp_path / "public", protected_ips=["127.0.0.1", "::1", "8.8.4.4"]
    )
    assert helper.load_config(env2["cfg"]).protected_ips_ready is True


@pytest.mark.parametrize("broad", ["0.0.0.0/0", "::/0"])
def test_config_rejects_default_route_protected_ips(tmp_path: Path, broad: str) -> None:
    env = _setup_env(tmp_path, protected_ips=["127.0.0.1", broad])
    with pytest.raises(helper.HelperError) as exc_info:
        helper.load_config(env["cfg"])
    assert exc_info.value.code == "CONFIG_ERROR"
    assert "default route" in exc_info.value.message


def test_cmd_timeout_is_clamped_to_backend_budget(tmp_path: Path) -> None:
    env = _setup_env(tmp_path)
    text = env["cfg"].read_text(encoding="utf-8")
    assert "cmd_timeout_seconds = 5" in text
    env["cfg"].write_text(
        text.replace("cmd_timeout_seconds = 5", "cmd_timeout_seconds = 60", 2),
        encoding="utf-8",
    )
    cfg = helper.load_config(env["cfg"])
    assert helper.MAX_CMD_TIMEOUT == 15.0
    assert cfg.targets["normal"].cmd_timeout == 15.0
    assert cfg.targets["edge"].cmd_timeout == 15.0


def test_toml_fallback_parses_shipped_example(tmp_path: Path, monkeypatch) -> None:
    example = REPO_ROOT / "deployment" / "nginx-ip-ban" / "nginx-ip-ban.toml.example"
    monkeypatch.setattr(helper, "tomllib", None)
    data = helper._load_toml(example)
    assert data["global"]["state_dir"] == "/var/lib/zvp5/nginx-ip-ban"
    assert data["global"]["max_entries"] == 2000
    assert data["global"]["protected_ips"] == ["127.0.0.1", "::1"]
    assert data["targets"]["normal"]["enabled"] is True
    assert data["targets"]["edge"]["enabled"] is False
    assert data["targets"]["normal"]["test_cmd"][0] == "/usr/sbin/nginx"
    assert data["targets"]["normal"]["include_check_files"][0] == "/etc/nginx/nginx.conf"


def test_chown_failure_is_journaled(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(helper.os, "geteuid", lambda: 0)

    def fail_chown(path, uid, gid):
        raise OSError("operation not permitted")

    monkeypatch.setattr(helper.os, "chown", fail_chown)
    dest = tmp_path / "out.bin"
    helper._atomic_write_bytes(dest, b"payload", mode=0o640, group_gid=33)

    err = capsys.readouterr().err
    assert "chown" in err
    assert "gid=33" in err
    assert dest.read_bytes() == b"payload"


def test_config_rejects_group_or_world_writable_file(tmp_path: Path) -> None:
    env = _setup_env(tmp_path)
    os.chmod(env["cfg"], stat.S_IRUSR | stat.S_IWUSR | stat.S_IWGRP | stat.S_IROTH)
    proc = _run_helper(env["cfg"])
    assert proc.returncode == 1
    assert "writable" in proc.stderr

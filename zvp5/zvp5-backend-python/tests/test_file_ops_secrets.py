"""全盘文件管理的凭据文件黑名单离线用例。

覆盖：``.env`` 及其前缀变体、常见凭据文件名被读/写/stat 拒绝；目录列举不受影响
（否则管理员连「这里有这几个文件」都看不到）；非点文件的 ``config.env`` 与普通
文本仍可正常读写。

2026-11 补丁：生产上真实存在的是**带后缀的备份**（``settings.py.bak.<时间戳>``、
``id_rsa.bak``）、sshd 默认密钥 ``ssh_key``，以及 ``.ssh`` / ``.git`` 目录。
精确名字匹配挡不住它们，现在按「前缀 + 扩展名 + 路径段」四层判定，本文件
逐类锁住语义，并确认普通用户文件不被误伤。

运行方式：``.venv/bin/python -m pytest tests/test_file_ops_secrets.py -q``
"""

from __future__ import annotations

import pytest

from services import file_ops


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.local",
        ".env.production",
        ".ENV",
        ".git-credentials",
        ".npmrc",
        ".pypirc",
        ".pgpass",
        ".my.cnf",
        "credentials",
        "credentials.json",
        "settings.py",
        "aes_key.txt",
        "rsa_private_key.pem",
        "id_ed25519",
    ],
)
def test_credential_names_are_protected(name: str) -> None:
    assert file_ops._is_protected_secret(f"/srv/app/{name}") is True


@pytest.mark.parametrize(
    "path",
    [
        # 生产前端机器上真实存在的备份：精确集合永远列不全时间戳。
        "/www/zvp5/backend/settings.py.bak.20261013121615",
        "/www/zvp5/backend/settings.py.bak",
        # sshd 默认私钥与授权名单（services/ssh_bridge.py 的默认路径）。
        "/www/zvp5/backend/ssh_key",
        "/www/zvp5/backend/ssh_key.pub",
        "/www/zvp5/u/authorized_keys",
        "/www/zvp5/u/authorized_keys2",
        "/www/zvp5/u/id_rsa.bak",
        "/www/zvp5/u/.ssh/id_rsa",
        "/www/zvp5/u/.SSH/id_ed25519",
        # Oracle 钱包/属性文件的备份与任意 .pem/.key。
        "/www/zvp5/u/ewallet.pem",
        "/www/zvp5/backend/foo.key",
        "/www/zvp5/backend/cwallet.sso.bak",
        "/www/zvp5/backend/tnsnames.ora.old",
        # 仓库自身：.git/config 里有远端地址与可能的凭据。
        "/www/zvp5/.git/config",
        "/www/zvp5/u/project/.git",
        # 本轮补充的真实部署路径/前缀。
        "/www/zvp5/adb-wallet-zvp5adb2",
        "/www/zvp5/adb-wallet-zvp5adb2/ewallet.pem",
        "/www/zvp5/adb-wallet-zvp5adb2/notes.txt",
        "/www/zvp5/u/wallet-backup.json",
        "/www/zvp5/backend/ssh_known_hosts",
        "/www/zvp5/backend/known_hosts",
        "/www/zvp5/backend/local_settings.py",
        "/www/zvp5/backend/local_settings.py.bak",
        "/www/zvp5/backend/zvp-secrets.env",
        "/www/zvp5/backend/ssh-targets.env",
        "/www/zvp5/backend/admin_pw.txt",
        "/www/zvp5/u/.bash_history",
        "/www/zvp5/u/.zsh_history",
        "/www/zvp5/u/.mysql_history",
        "/www/zvp5/u/.psql_history",
        "/www/zvp5/backend/anything.sso",
    ],
)
def test_backup_and_directory_variants_are_protected(path: str) -> None:
    assert file_ops._is_protected_secret(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "/www/zvp5/adb-wallet-zvp5adb2",
        "/www/zvp5/backend/ssh_known_hosts",
        "/www/zvp5/backend/settings.py",
        "/www/zvp5/backend/.env",
        "/www/zvp5/backend/.env.production",
        "/www/zvp5/backend/ssh_key",
        "/www/zvp5/backend/rsa_private_key.pem",
    ],
)
def test_resolve_path_rejects_real_deployment_secrets(tmp_path, monkeypatch, path: str) -> None:
    monkeypatch.setattr(file_ops, "ALLOWED_ROOTS", (str(tmp_path),))
    relative = path.removeprefix("/www/zvp5").lstrip("/")
    target = tmp_path / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("SECRET=1\n", encoding="utf-8")

    with pytest.raises(file_ops.FileOpError) as caught:
        file_ops.resolve_path(str(target))
    assert caught.value.status_code == 403


def test_symlink_to_protected_secret_is_rejected(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(file_ops, "ALLOWED_ROOTS", (str(tmp_path),))
    secret = tmp_path / "aes_key.txt"
    secret.write_text("key", encoding="utf-8")
    link = tmp_path / "benign.txt"
    link.symlink_to(secret)

    with pytest.raises(file_ops.FileOpError) as caught:
        file_ops.resolve_path(str(link))
    assert caught.value.status_code == 403
    with pytest.raises(file_ops.FileOpError) as entry:
        file_ops.resolve_entry_path(str(link))
    assert entry.value.status_code == 403


def test_every_exact_basename_still_matches() -> None:
    """精确名单项不能在前缀/后缀重构中被误删。"""
    for name in file_ops.PROTECTED_BASENAMES:
        assert file_ops._is_protected_secret(f"/www/zvp5/u/{name}") is True, name


@pytest.mark.parametrize(
    "name",
    ["config.env", "notes.txt", "environment.md", "settings_backup.txt"],
)
def test_ordinary_names_are_not_protected(name: str) -> None:
    assert file_ops._is_protected_secret(f"/srv/app/{name}") is False


def test_credentials_prefix_is_deliberately_broad() -> None:
    """``credentials`` 前缀按设计挡掉 ``credentials.txt`` 之类的变体。

    收紧是有意的：文件名以 credentials 开头就按凭据处理，不再猜「这看起来像
    普通文本」。普通用户文件的误伤面由下一组用例锁住。
    """
    assert file_ops._is_protected_secret("/www/zvp5/u/credentials.txt") is True
    assert file_ops._is_protected_secret("/www/zvp5/u/credentials_backup.csv") is True


@pytest.mark.parametrize(
    "path",
    [
        "/www/zvp5/u/photo.jpg",
        "/www/zvp5/u/notes.txt",
        "/www/zvp5/u/.config/app/config.yaml",
        "/www/zvp5/frontend-dist/index.html",
        "/www/zvp5/backend/app.py",
    ],
)
def test_user_files_are_not_blocked(path: str) -> None:
    assert file_ops._is_protected_secret(path) is False


@pytest.mark.parametrize("name", [".env", ".env.production", ".git-credentials"])
def test_read_write_and_stat_are_rejected(tmp_path, name: str) -> None:
    target = tmp_path / name
    target.write_text("SECRET=1\n", encoding="utf-8")

    with pytest.raises(file_ops.FileOpError) as preview:
        file_ops.preview_file(str(target))
    assert preview.value.status_code == 403

    with pytest.raises(file_ops.FileOpError) as written:
        file_ops.write_text(str(target), "SECRET=2\n", "utf-8")
    assert written.value.status_code == 403

    with pytest.raises(file_ops.FileOpError) as stat:
        file_ops.stat_entry(str(target))
    assert stat.value.status_code == 403


def test_listing_still_shows_the_entries(tmp_path) -> None:
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("hi\n", encoding="utf-8")

    page = file_ops.list_dir(str(tmp_path))
    names = {entry["name"] for entry in page["entries"]}

    assert names == {".env", "notes.txt"}


def test_ordinary_files_are_untouched(tmp_path) -> None:
    config = tmp_path / "config.env"
    config.write_text("DEBUG=1\n", encoding="utf-8")

    assert file_ops.preview_file(str(config))["content"] == "DEBUG=1\n"
    assert file_ops.write_text(str(config), "DEBUG=0\n", "utf-8")["size"] == 8

    notes = tmp_path / "notes.txt"
    notes.write_text("hello\n", encoding="utf-8")
    assert file_ops.preview_file(str(notes))["content"] == "hello\n"


@pytest.mark.parametrize(
    "path",
    [
        "/www/zvp5/u/id_dsa",
        "/www/zvp5/u/id_dsa.bak",
        "/www/zvp5/u/.python_history",
        "/www/zvp5/u/.lesshst",
        "/www/zvp5/u/.netrc",
        "/www/zvp5/u/.docker/config.json",
        "/www/zvp5/u/.kube/config",
        "/www/zvp5/u/.aws/credentials",
        "/www/zvp5/backend/.envrc",
        "/www/zvp5/backend/cwallet.sso",
    ],
)
def test_l2_credential_paths_are_protected(path: str) -> None:
    assert file_ops._is_protected_secret(path) is True


def _reader(payload: bytes):
    chunks = [payload]

    async def read(_size: int) -> bytes:
        return chunks.pop(0) if chunks else b""

    return read


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        "settings.py",
        ".env",
        "aes_key.txt",
        "ssh_key",
        "local_settings.py.bak",
        "tnsnames.ora",
        "cwallet.sso",
        ".python_history",
    ],
)
async def test_save_upload_cannot_overwrite_protected_files(
    tmp_path, monkeypatch, name: str
) -> None:
    monkeypatch.setattr(file_ops, "ALLOWED_ROOTS", (str(tmp_path),))
    target = tmp_path / name
    target.write_text("KEEP=1\n", encoding="utf-8")

    with pytest.raises(file_ops.FileOpError) as caught:
        await file_ops.save_upload(
            str(tmp_path), name, _reader(b"PWNED\n"), overwrite=True
        )

    assert caught.value.status_code == 403
    assert target.read_text(encoding="utf-8") == "KEEP=1\n"


@pytest.mark.asyncio
async def test_save_upload_rejects_new_protected_name_and_symlink(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(file_ops, "ALLOWED_ROOTS", (str(tmp_path),))
    with pytest.raises(file_ops.FileOpError) as caught:
        await file_ops.save_upload(
            str(tmp_path), "ssh_key", _reader(b"KEY\n"), overwrite=True
        )
    assert caught.value.status_code == 403
    assert not (tmp_path / "ssh_key").exists()

    secret = tmp_path / "aes_key.txt"
    secret.write_text("KEEP=1\n", encoding="utf-8")
    link = tmp_path / "upload.txt"
    link.symlink_to(secret)
    with pytest.raises(file_ops.FileOpError) as linked:
        await file_ops.save_upload(
            str(tmp_path), "upload.txt", _reader(b"PWNED\n"), overwrite=True
        )
    assert linked.value.status_code == 403
    assert secret.read_text(encoding="utf-8") == "KEEP=1\n"


@pytest.mark.asyncio
async def test_save_upload_still_writes_ordinary_files(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(file_ops, "ALLOWED_ROOTS", (str(tmp_path),))

    result = await file_ops.save_upload(
        str(tmp_path), "notes.txt", _reader(b"hello\n"), overwrite=True
    )

    assert result["name"] == "notes.txt"
    assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "hello\n"

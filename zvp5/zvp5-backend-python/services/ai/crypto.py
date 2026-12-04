"""AI 凭据的对称加解密（AES-256-GCM）。

为什么加密而不是哈希：上游 api_key 必须能还原成明文去发请求，哈希做不到；所以
库里存的是密文，主密钥留在进程环境（``ZVP5_AI_KEY_SECRET``）或 ``aes_key.txt``
（路径解析见 :mod:`util.platform_key`，生产推荐 systemd ``LoadCredential``），
数据库备份泄露不等于凭据泄露。

为什么 GCM：自带完整性校验。密文被改一个字节，``decrypt_and_verify`` 会抛错，
我们就能把「库里数据坏了」与「换过主密钥」区分成同一种可观测结果（502），而不是
拿一段乱码去调上游。

主密钥是**派生**的而不是直接用文件内容：``aes_key.txt`` 是 65 字节的随机串，
长度本身不保证是 32；SHA-256 把任意长度收敛成 AES-256 要的 32 字节，且加了一段
域分隔前缀，避免这把密钥被同仓库里别的用途复用。
"""

from __future__ import annotations

import base64
import hashlib
import os

from Crypto.Cipher import AES

from util import platform_key

_SECRET_ENV = "ZVP5_AI_KEY_SECRET"
#: 轮换前的旧主密钥（换行/逗号分隔，可放多把）。只用于**解密**存量密文与
#: 判断「这条密文该用新密钥重写」，不会用来加密新数据。
_PREVIOUS_ENV = "ZVP5_AI_KEY_SECRET_PREVIOUS"
#: 与当前密钥同目录的旧密钥文件后缀；运维把轮换前的文件改名即可，不必改 unit。
_PREVIOUS_SUFFIXES = (".prev", ".previous", ".old")
_KEY_SALT = b"zvms-ai-credential-v1:"
_NONCE_BYTES = 12  # GCM 的推荐长度；随机 nonce 复用会直接摧毁 GCM 的安全性
_TAG_BYTES = 16
_HINT_VISIBLE = 4
_MIN_HINTABLE = 12

#: 当前密钥在最前，其后是轮换前的历史密钥（顺序只影响命中速度）。
#: 名字保留 ``_master_key``：既有测试把它置 None 来清缓存。
_master_key: list[bytes] | None = None


def _split_secrets(value: str) -> list[str]:
    """一把或多把密钥的文本形态 → 去空白后的列表（逗号/换行分隔）。"""
    return [item.strip() for item in value.replace(",", "\n").splitlines() if item.strip()]


def _load_secrets() -> list[str]:
    """当前密钥 + 历史密钥；当前密钥缺失是运维错误，历史密钥缺失是正常状态。

    这里必须 ``strip()``：历史实现读文件后就去空白，生产密文都是用去掉换行的
    64 字符派生的；改成保留换行会让所有已存密文变成不可读。
    """
    values: list[str] = []
    current = os.environ.get(_SECRET_ENV)
    if current:
        values.append(current.strip())
    else:
        try:
            raw = platform_key.read_text()
        except platform_key.KeyMaterialError as exc:
            raise ValueError("credential key material is unavailable") from exc
        text = raw.strip()
        if not text:
            raise ValueError("credential key material is unavailable")
        values.append(text)

    previous = os.environ.get(_PREVIOUS_ENV)
    if previous:
        values.extend(_split_secrets(previous))
    path = platform_key.resolve_path()
    if path is not None:
        for suffix in _PREVIOUS_SUFFIXES:
            try:
                text = path.with_name(path.name + suffix).read_text(
                    encoding="utf-8"
                ).strip()
            except (OSError, UnicodeError):
                continue
            if text:
                values.append(text)

    # 去重但保持顺序：同一把密钥出现两次没有意义。
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            unique.append(value)
    return unique


def _keys() -> list[bytes]:
    """懒加载 + 进程内缓存：当前密钥在前，历史密钥只用于兼容旧密文。"""
    global _master_key
    if _master_key is None:
        _master_key = [
            hashlib.sha256(_KEY_SALT + secret.encode()).digest()
            for secret in _load_secrets()
        ]
    return _master_key


def _key() -> bytes:
    """加密只用当前密钥。"""
    return _keys()[0]


def _decode(token: str, key: bytes) -> str:
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    if len(raw) <= _NONCE_BYTES + _TAG_BYTES:
        raise ValueError("token too short")
    nonce = raw[:_NONCE_BYTES]
    ciphertext = raw[_NONCE_BYTES:-_TAG_BYTES]
    tag = raw[-_TAG_BYTES:]
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    return cipher.decrypt_and_verify(ciphertext, tag).decode("utf-8")


def encrypt_secret(plaintext: str) -> str:
    """随机 nonce + 密文 + tag 打包成一段 urlsafe base64，便于塞进 VARCHAR2。"""
    if not isinstance(plaintext, str):
        raise TypeError("plaintext must be str")
    cipher = AES.new(_key(), AES.MODE_GCM, nonce=os.urandom(_NONCE_BYTES))
    ciphertext, tag = cipher.encrypt_and_digest(plaintext.encode("utf-8"))
    return base64.urlsafe_b64encode(cipher.nonce + ciphertext + tag).decode("ascii")


def decrypt_secret(token: str) -> str:
    """解密失败统一抛同一个 ``ValueError``。

    异常信息里不带密文也不带明文：这段字符串会一路飘到日志里，密文虽然解不开，
    但把它写进日志等于给攻击者送一份离线爆破素材。

    依次尝试当前密钥与轮换前的历史密钥（见 :func:`_load_secrets`）。历史密钥
    只读不写；命中后调用方可以调用 :func:`reencrypt_if_needed` 把这一行迁到
    当前密钥上。
    """
    return decrypt_secret_with_status(token)[0]


def decrypt_secret_with_status(token: str) -> tuple[str, bool]:
    """``(明文, 是否用了历史密钥)``；全都不匹配时抛 ``ValueError``。

    第二项为 ``True`` = 这条密文是旧密钥时代的，调用方应尽快用
    :func:`encrypt_secret` 重写该行——否则下一次真正删掉旧密钥时又解不开。
    """
    keys = _keys()  # 主密钥缺失是运维问题，错误信息要能被区分出来
    for index, key in enumerate(keys):
        try:
            return _decode(token, key), index > 0
        except Exception:
            continue
    raise ValueError("credential cannot be decrypted")


def reencrypt_if_needed(token: str) -> tuple[str, str | None]:
    """``(明文, 新密文 | None)``；用当前密钥能解开时第二项为 ``None``。

    调用方拿第二项去更新数据库即可；解密失败照 :func:`decrypt_secret` 抛错。
    """
    plaintext, rotated = decrypt_secret_with_status(token)
    return plaintext, (encrypt_secret(plaintext) if rotated else None)


def reset_cache() -> None:
    """测试/轮换后清掉进程内派生缓存（生产换密钥仍需重启服务）。"""
    global _master_key
    _master_key = None


def key_hint(plaintext: str) -> str:
    """给管理界面认 key 用：只露末四位。

    短 key 连末四位也不给：8 位 key 露出 4 位等于泄了一半熵，门槛定在 12 位
    （主流上游 key 都远长于此），低于它一律 ``****``。
    """
    text = (plaintext or "").strip()
    if len(text) < _MIN_HINTABLE:
        return "****"
    return text[-_HINT_VISIBLE:]


__all__ = [
    "decrypt_secret",
    "decrypt_secret_with_status",
    "encrypt_secret",
    "key_hint",
    "reencrypt_if_needed",
    "reset_cache",
]

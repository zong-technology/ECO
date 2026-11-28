import os
from ipaddress import ip_address
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class Vault:
    """Encrypt provider credentials with an independent local key."""

    def __init__(self, directory: Path):
        key_path = directory / "credentials.key"
        try:
            with key_path.open("rb") as key_file:
                key = key_file.read()
        except FileNotFoundError:
            key = Fernet.generate_key()
            try:
                descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                raise RuntimeError("另一个 ECO 实例正在初始化数据目录，请稍后重试") from None
            with os.fdopen(descriptor, "wb") as key_file:
                key_file.write(key)
        self.cipher = Fernet(key)

    def encrypt(self, secret: str) -> bytes:
        return self.cipher.encrypt(secret.encode())

    def decrypt(self, ciphertext: bytes | None) -> str:
        try:
            return self.cipher.decrypt(ciphertext).decode() if ciphertext else ""
        except InvalidToken:
            raise ValueError("密钥无法解密，请重新保存模型密钥") from None


def browser_allowed(host: str, origin: str | None, marker: str | None) -> bool:
    hostname = host.partition(":")[0]
    return (
        hostname in {"localhost", "127.0.0.1"}
        and marker == "1"
        and (origin is None or origin == f"http://{host}")
    )



def is_loopback(client: tuple[str, int] | None) -> bool:
    if not client:
        return False
    try:
        return ip_address(client[0]).is_loopback
    except ValueError:
        return False

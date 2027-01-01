"""Resolve a sealed DeepSeek credential only in the server process.

Provision the Fernet key and the token as separate secret bindings. Never put
the resolved text back in os.environ (subprocesses inherit that environment).
"""
import os

_PREFIX = "fernet:v1:"
_process_wrap = None


def bind_container_secret():
    """Keep the wrapping key out of the environment of child tools."""
    global _process_wrap
    if "PAEG_DEEPSEEK_WRAP" in os.environ:
        _process_wrap = os.environ.pop("PAEG_DEEPSEEK_WRAP")
        if not sealed() or not deepseek_key():
            raise RuntimeError("请检查服务器的模型密文配置。")



def deepseek_key():
    value = os.getenv("DEEPSEEK_API_KEY", "")
    wrapping = _process_wrap or os.getenv("PAEG_DEEPSEEK_WRAP", "")
    if not wrapping and not value.startswith("fernet:"):
        return value  # backwards-compatible standalone installations
    if value.startswith(_PREFIX) and wrapping:
        try:
            from cryptography.fernet import Fernet, InvalidToken
            raw = Fernet(wrapping.encode("ascii")).decrypt(value[len(_PREFIX):].encode("ascii"))
            clear = raw.decode("ascii")
            if clear.startswith("sk-") and clear.isprintable() and not any(c.isspace() for c in clear):
                return clear
        except (ValueError, TypeError, ImportError):
            pass
        except InvalidToken:
            pass
    raise RuntimeError("无法验证模型凭据。请检查服务器的密文和解密配置。") from None


def sealed():
    return os.getenv("DEEPSEEK_API_KEY", "").startswith(_PREFIX) and bool(_process_wrap or os.getenv("PAEG_DEEPSEEK_WRAP"))

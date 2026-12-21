"""P272: 局域网 TLS 自签名证书生成、指纹查验与 HTTPS 服务端安全上下文管理器"""
from __future__ import annotations

import hashlib
import os
import shutil
import ssl
import subprocess
import tempfile
from typing import Any, Dict, Iterable, Optional

from security_headers import SecurityPolicy


def _openssl_binary() -> Optional[str]:
    path = shutil.which("openssl")
    if not path and os.name == "nt":
        bundled = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                               "Git", "usr", "bin", "openssl.exe")
        if os.path.isfile(bundled):
            return bundled
    return path


def generate_lan_self_signed_cert(
    cert_path: str,
    key_path: str,
    *,
    common_name: str = "momontum-ops-lan",
    lan_ips: Iterable[str] = ("127.0.0.1",),
    dns_names: Iterable[str] = ("localhost",),
    days: int = 365,
    policy: Optional[SecurityPolicy] = None,
) -> Dict[str, Any]:
    """使用本机 openssl 生成仅绑定局域网 SAN 的自签名 RSA 2048 证书（供 Windows / 鸿蒙 HTTPS 联调）。"""
    openssl_bin = _openssl_binary()
    if not openssl_bin:
        raise RuntimeError("OPENSSL_NOT_FOUND")

    pol = policy or SecurityPolicy()
    san_entries = []
    for ip in lan_ips:
        ip_str = str(ip).strip()
        if not pol.is_ip_allowed(ip_str):
            raise ValueError(f"FORBIDDEN_NON_LAN_CERT_IP:{ip_str}")
        san_entries.append(f"IP:{ip_str}")
    for d in dns_names:
        d_str = str(d).strip()
        if d_str:
            san_entries.append(f"DNS:{d_str}")
    if not san_entries:
        san_entries = ["IP:127.0.0.1", "DNS:localhost"]

    os.makedirs(os.path.dirname(os.path.abspath(cert_path)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(key_path)), exist_ok=True)

    # 使用临时 OpenSSL 配置文件以兼容 OpenSSL 1.1.1 / 3.x
    cfg_text = (
        "[req]\n"
        "distinguished_name = req_distinguished_name\n"
        "x509_extensions = v3_req\n"
        "prompt = no\n"
        "[req_distinguished_name]\n"
        f"CN = {common_name}\n"
        "[v3_req]\n"
        "basicConstraints = CA:FALSE\n"
        "keyUsage = digitalSignature, keyEncipherment\n"
        "extendedKeyUsage = serverAuth\n"
        f"subjectAltName = {','.join(san_entries)}\n"
    )

    fd, cfg_path = tempfile.mkstemp(prefix="ops_tls_", suffix=".cnf")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(cfg_text)
        cmd = [
            openssl_bin,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-sha256",
            "-days",
            str(max(1, int(days))),
            "-keyout",
            key_path,
            "-out",
            cert_path,
            "-config",
            cfg_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"OPENSSL_CERT_GEN_FAILED:{proc.stderr.strip()[:240]}")
    finally:
        if os.path.exists(cfg_path):
            os.remove(cfg_path)

    return inspect_certificate(cert_path, key_path=key_path)


def inspect_certificate(cert_path: str, *, key_path: Optional[str] = None) -> Dict[str, Any]:
    """解析证书文件 SHA-256 指纹与元数据（兼容无 openssl 环境降级返回 PEM SHA-256）。"""
    if not cert_path or not os.path.exists(cert_path):
        raise FileNotFoundError(f"CERT_NOT_FOUND:{cert_path}")

    raw_bytes = open(cert_path, "rb").read()
    pem_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    info: Dict[str, Any] = {
        "cert_path": cert_path,
        "key_path": key_path or "",
        "pem_sha256": pem_sha256,
        "subject": "",
        "not_before": "",
        "not_after": "",
        "fingerprint_sha256": "",
    }

    openssl_bin = _openssl_binary()
    if openssl_bin:
        proc = subprocess.run(
            [openssl_bin, "x509", "-in", cert_path, "-noout", "-subject", "-dates", "-fingerprint", "-sha256"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if line.startswith("subject="):
                    info["subject"] = line.split("=", 1)[1].strip()
                elif line.startswith("notBefore="):
                    info["not_before"] = line.split("=", 1)[1].strip()
                elif line.startswith("notAfter="):
                    info["not_after"] = line.split("=", 1)[1].strip()
                elif "Fingerprint=" in line:
                    info["fingerprint_sha256"] = line.split("=", 1)[1].strip()
    return info


def build_server_ssl_context(cert_path: str, key_path: str) -> ssl.SSLContext:
    """构建强制 TLS 1.2+ 的服务端 SSLContext。"""
    if not os.path.exists(cert_path) or not os.path.exists(key_path):
        raise FileNotFoundError("TLS_CERT_OR_KEY_MISSING")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
    return ctx

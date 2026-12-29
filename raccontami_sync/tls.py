"""The server's own certificate, so the app and the server talk over an encrypted link.

There is no public name for a computer at home and nobody to vouch for it, so the server makes
its certificate itself on the first start and keeps it in the data folder. The app does not ask
"who signed this?" but "is this the certificate I was paired with?": it remembers the SHA-256
of the certificate (its fingerprint). To pair, the reader compares a short code, the start of
that fingerprint, between this window and the app.

Losing the two files only means pairing again; they are made anew on the next start.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import secrets
import ssl
from pathlib import Path

from . import jsonfile

CERT, KEY = "tls-cert.pem", "tls-key.pem"
YEARS = 20


def ensure_certificate(data: Path) -> tuple[Path, Path]:
    """The certificate and key files in [data], made on the first call. Needs the "cryptography" package."""
    cert, key = data / CERT, data / KEY
    if cert.exists() and key.exists():
        return cert, key
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Raccontami server")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        # a day back: a phone whose clock runs a little behind must not find it "not yet valid"
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365 * YEARS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        # the address of a computer at home changes, so no address is written in: the app checks the fingerprint
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("raccontami.local")]), critical=False)
        .sign(private, hashes.SHA256())
    )
    data.mkdir(parents=True, exist_ok=True)
    tag = f"{os.getpid()}-{secrets.token_hex(4)}.tmp"
    key_tmp, cert_tmp = key.with_name(f"{key.name}.{tag}"), cert.with_name(f"{cert.name}.{tag}")
    binary = getattr(os, "O_BINARY", 0)
    try:
        key_bytes = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption())
        with os.fdopen(os.open(key_tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | binary, 0o600), "wb") as f:
            jsonfile.give_to_owner(key_tmp, f.fileno())
            f.write(key_bytes)
        with os.fdopen(os.open(cert_tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | binary, 0o666), "wb") as f:
            jsonfile.give_to_owner(cert_tmp, f.fileno())
            f.write(certificate.public_bytes(serialization.Encoding.PEM))
        os.replace(key_tmp, key)
        os.replace(cert_tmp, cert)
    except BaseException:
        for tmp in (key_tmp, cert_tmp):
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return cert, key


def fingerprint(cert: Path) -> str:
    """SHA-256 of the certificate as the app sees it in the handshake (hex, lower case): what the app remembers."""
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))).hexdigest()


def digit_code(fp: str) -> str:
    """The start of a fingerprint as digits in groups of four, to compare by eye:
    "0458 4939 0331 2265 6608": its first 64 bits written as a number of 20 digits, which are
    compared with fewer mistakes than letters mixed with digits. The app works it out the same way."""
    return " ".join(f"{int(fp[:16], 16):020d}"[i:i + 4] for i in range(0, 20, 4))

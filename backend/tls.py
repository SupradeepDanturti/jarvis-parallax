"""Private local HTTPS authority; Windows protects its signing key with DPAPI."""
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .connection_info import connection_directories, network_addresses


def dpapi(data, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, output = Blob(len(data), buffer), Blob()
    function = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), wintypes.LPCWSTR, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(output.data)


def private_bytes(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def ensure_tls(directory, addresses=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    ca_path, ca_key_path = directory / 'ca.pem', directory / 'ca-key.dpapi'
    if ca_path.exists() != ca_key_path.exists():
        raise RuntimeError('Local CA files are incomplete. Restore them rather than silently changing device trust.')
    if not ca_path.exists():
        if os.name != 'nt':
            raise RuntimeError('The local CA setup uses Windows DPAPI.')
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'G16 Command Center Local CA')])
        ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
              .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1825))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
        ca_key_path.write_bytes(dpapi(private_bytes(ca_key)))
        ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    else:
        ca = x509.load_pem_x509_certificate(ca_path.read_bytes())
        ca_key = serialization.load_pem_private_key(dpapi(ca_key_path.read_bytes(), decrypt=True), password=None)
    if ca.not_valid_after_utc < now + timedelta(days=14):
        raise RuntimeError('The local CA is expiring; renew device trust explicitly.')
    (directory / 'G16 Dashboard CA.cer').write_bytes(ca.public_bytes(serialization.Encoding.DER))
    addresses = network_addresses() if addresses is None else addresses
    names = [x509.DNSName('localhost'), x509.DNSName(socket.gethostname().lower()),
             x509.IPAddress(ipaddress.ip_address('127.0.0.1')), x509.IPAddress(ipaddress.ip_address('::1'))]
    names += [x509.IPAddress(ipaddress.ip_address(ip)) for _, ip in addresses]
    sans = x509.SubjectAlternativeName(list(dict.fromkeys(names)))
    cert_path, key_path = directory / 'server.pem', directory / 'server-key.pem'
    if cert_path.exists() and key_path.exists():
        current = x509.load_pem_x509_certificate(cert_path.read_bytes())
        if set(current.extensions.get_extension_for_class(x509.SubjectAlternativeName).value) == set(sans) and current.not_valid_after_utc > now + timedelta(days=14):
            return False
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    certificate = (x509.CertificateBuilder()
                   .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'G16 Command Center')]))
                   .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=180))
                   .add_extension(sans, critical=False)
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .add_extension(x509.KeyUsage(True, False, True, False, False, False, False, False, False), critical=True)
                   .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                   .sign(ca_key, hashes.SHA256()))
    key_path.write_bytes(private_bytes(key))
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM))
    return True


def export_public_certificate(directory, logger=None):
    source = Path(directory) / 'G16 Dashboard CA.cer'
    log = logger or logging.getLogger('g16.tls')
    for target in connection_directories():
        try:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target / source.name)
        except OSError as exc:
            log.warning('Could not export public CA certificate to %s: %s', target, exc)


def _current_user_sid() -> str | None:
    if os.name != 'nt':
        return None
    TOKEN_QUERY = 0x0008
    TokenUser = 1

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', wintypes.DWORD)]

    class TOKEN_USER(ctypes.Structure):
        _fields_ = [('User', SID_AND_ATTRIBUTES)]

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi32 = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            needed = wintypes.DWORD(0)
            advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(needed))
            if needed.value == 0:
                return None
            buf = (ctypes.c_byte * needed.value)()
            if not advapi32.GetTokenInformation(token, TokenUser, buf, needed.value, ctypes.byref(needed)):
                return None
            user_info = ctypes.cast(buf, ctypes.POINTER(TOKEN_USER)).contents
            sid_ptr = wintypes.LPWSTR()
            if not advapi32.ConvertSidToStringSidW(user_info.User.Sid, ctypes.byref(sid_ptr)):
                return None
            try:
                return sid_ptr.value
            finally:
                kernel32.LocalFree(sid_ptr)
        finally:
            kernel32.CloseHandle(token)
    except OSError:
        return None


def protect_private_directory(private_dir: Path, logger: logging.Logger | None = None) -> bool:
    private_dir = Path(private_dir)
    private_dir.mkdir(parents=True, exist_ok=True)
    if os.name != 'nt':
        return True
    log = logger or logging.getLogger('g16.tls')
    sid = _current_user_sid()
    if not sid:
        log.warning('Could not resolve current user SID to restrict ACLs on %s', private_dir)
        return False
    icacls = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'icacls.exe'
    cmd = [
        str(icacls),
        str(private_dir),
        '/inheritance:r',
        '/grant:r',
        f'*{sid}:(OI)(CI)F',
        '*S-1-5-18:(OI)(CI)F',
        '*S-1-5-32-544:(OI)(CI)F',
    ]
    try:
        result = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except OSError as exc:
        log.warning('Failed to invoke icacls on %s: %s', private_dir, exc)
        return False
    if result.returncode != 0:
        log.warning(
            'icacls returned exit %s for %s: %s',
            result.returncode,
            private_dir,
            (result.stderr or result.stdout or '').strip(),
        )
        return False
    return True


def is_ca_trusted(cer_path: Path) -> bool:
    if os.name != 'nt':
        return False
    try:
        der = Path(cer_path).read_bytes()
    except OSError:
        return False

    sha1_bytes = hashlib.sha1(der).digest()
    X509_ASN_ENCODING = 0x00000001
    PKCS_7_ASN_ENCODING = 0x00010000
    ENCODING = X509_ASN_ENCODING | PKCS_7_ASN_ENCODING
    CERT_FIND_SHA1_HASH = 0x00010000

    class CRYPT_HASH_BLOB(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    crypt32.CertOpenSystemStoreW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    crypt32.CertOpenSystemStoreW.restype = ctypes.c_void_p
    crypt32.CertCloseStore.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    crypt32.CertCloseStore.restype = wintypes.BOOL
    crypt32.CertFindCertificateInStore.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
    ]
    crypt32.CertFindCertificateInStore.restype = ctypes.c_void_p
    crypt32.CertFreeCertificateContext.argtypes = [ctypes.c_void_p]
    crypt32.CertFreeCertificateContext.restype = wintypes.BOOL

    store = crypt32.CertOpenSystemStoreW(None, 'ROOT')
    if not store:
        return False
    try:
        hash_buf = (ctypes.c_ubyte * len(sha1_bytes)).from_buffer_copy(sha1_bytes)
        blob = CRYPT_HASH_BLOB(len(sha1_bytes), hash_buf)
        existing = crypt32.CertFindCertificateInStore(
            store, ENCODING, 0, CERT_FIND_SHA1_HASH, ctypes.byref(blob), None,
        )
        if existing:
            crypt32.CertFreeCertificateContext(existing)
            return True
        return False
    finally:
        crypt32.CertCloseStore(store, 0)


def trust_ca_certificate(cer_path: Path, logger: logging.Logger | None = None) -> bool:
    if os.name != 'nt':
        return False
    log = logger or logging.getLogger('g16.tls')
    try:
        der = Path(cer_path).read_bytes()
    except OSError as exc:
        log.warning('Could not read CA certificate %s: %s', cer_path, exc)
        return False

    sha1_bytes = hashlib.sha1(der).digest()
    X509_ASN_ENCODING = 0x00000001
    PKCS_7_ASN_ENCODING = 0x00010000
    ENCODING = X509_ASN_ENCODING | PKCS_7_ASN_ENCODING
    CERT_FIND_SHA1_HASH = 0x00010000
    CERT_STORE_ADD_REPLACE_EXISTING = 3

    class CRYPT_HASH_BLOB(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    crypt32.CertOpenSystemStoreW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    crypt32.CertOpenSystemStoreW.restype = ctypes.c_void_p
    crypt32.CertCloseStore.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    crypt32.CertCloseStore.restype = wintypes.BOOL
    crypt32.CertFindCertificateInStore.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
    ]
    crypt32.CertFindCertificateInStore.restype = ctypes.c_void_p
    crypt32.CertFreeCertificateContext.argtypes = [ctypes.c_void_p]
    crypt32.CertFreeCertificateContext.restype = wintypes.BOOL
    crypt32.CertAddEncodedCertificateToStore.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, ctypes.c_char_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    crypt32.CertAddEncodedCertificateToStore.restype = wintypes.BOOL

    store = crypt32.CertOpenSystemStoreW(None, 'ROOT')
    if not store:
        log.warning('Could not open CurrentUser ROOT store (error %s)', ctypes.get_last_error())
        return False
    try:
        hash_buf = (ctypes.c_ubyte * len(sha1_bytes)).from_buffer_copy(sha1_bytes)
        blob = CRYPT_HASH_BLOB(len(sha1_bytes), hash_buf)
        existing = crypt32.CertFindCertificateInStore(
            store, ENCODING, 0, CERT_FIND_SHA1_HASH, ctypes.byref(blob), None,
        )
        if existing:
            crypt32.CertFreeCertificateContext(existing)
            return True
        added = crypt32.CertAddEncodedCertificateToStore(
            store, ENCODING, der, len(der), CERT_STORE_ADD_REPLACE_EXISTING, None,
        )
        if added:
            return True
        log.warning('Skipped CurrentUser Root CA trust import (error %s)', ctypes.get_last_error())
        return False
    finally:
        crypt32.CertCloseStore(store, 0)


def bootstrap_local_https(root: str | Path, *, trust_store: bool = True, logger: logging.Logger | None = None) -> dict:
    root_path = Path(root).resolve()
    private_dir = root_path / '.state' / 'private'
    tls_dir = private_dir / 'tls'
    acl_ok = protect_private_directory(private_dir, logger=logger)
    rotated = ensure_tls(tls_dir)
    export_public_certificate(tls_dir, logger=logger)
    cer_path = tls_dir / 'G16 Dashboard CA.cer'
    skip_trust = os.environ.get('AETHERDECK_SKIP_CA_TRUST', '').strip().lower() in {'1', 'true', 'yes'}
    trusted = trust_ca_certificate(cer_path, logger=logger) if (trust_store and not skip_trust) else False
    return {
        'tls_dir': tls_dir,
        'cer_path': cer_path,
        'rotated': rotated,
        'acl_ok': acl_ok,
        'trusted': trusted,
    }


if __name__ == '__main__':
    from backend.paths import app_root
    root = app_root()
    tls = root / '.state/private/tls'
    ensure_tls(tls)
    export_public_certificate(tls)
    cert = x509.load_pem_x509_certificate((tls / 'ca.pem').read_bytes())
    print('Certificate:', tls / 'G16 Dashboard CA.cer')
    print('CA SHA-256 fingerprint:', cert.fingerprint(hashes.SHA256()).hex().upper())

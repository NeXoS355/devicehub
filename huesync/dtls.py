"""DTLS 1.2 client with pre-shared keys, via ctypes against libssl.

The Hue Entertainment API wants UDP datagrams over DTLS-PSK on port 2100.
Python has no DTLS in the standard library and there is no packaged binding on
this system, so bind the handful of OpenSSL symbols we need directly.  Each
SSL_write becomes exactly one datagram, which is what the protocol requires.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import socket
import time

BIO_NOCLOSE = 0x00
BIO_CTRL_DGRAM_SET_CONNECTED = 32
SSL_OP_NO_QUERY_MTU = 0x00001000
DTLS_CTRL_GET_TIMEOUT = 73
DTLS_CTRL_HANDLE_TIMEOUT = 74
DTLS_CTRL_SET_LINK_MTU = 120
SSL_ERROR_WANT_READ = 2
SSL_ERROR_WANT_WRITE = 3
CIPHERS = b"PSK-AES128-GCM-SHA256:PSK-AES256-GCM-SHA384:@SECLEVEL=0"

# Every pointer is c_void_p on purpose: ctypes converts a c_char_p *callback
# parameter* into an immutable Python bytes object, which destroys the address
# we have to write the identity and the key into.
PSK_CB = ctypes.CFUNCTYPE(
    ctypes.c_uint,              # returns psk length
    ctypes.c_void_p,            # SSL *
    ctypes.c_void_p,            # const char *hint
    ctypes.c_void_p,            # char *identity  (out)
    ctypes.c_uint,              # max identity len
    ctypes.c_void_p,            # unsigned char *psk (out)
    ctypes.c_uint,              # max psk len
)


def _load(names: tuple[str, ...]) -> ctypes.CDLL:
    for name in names:
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    found = ctypes.util.find_library(names[0].split(".")[0].removeprefix("lib"))
    if found:
        return ctypes.CDLL(found)
    raise RuntimeError(f"cannot load any of {names}")


_SSL = _load(("libssl.so.3", "libssl.so.1.1", "libssl.so"))
_CRYPTO = _load(("libcrypto.so.3", "libcrypto.so.1.1", "libcrypto.so"))

_SSL.DTLS_client_method.restype = ctypes.c_void_p
_SSL.SSL_CTX_new.argtypes = [ctypes.c_void_p]
_SSL.SSL_CTX_new.restype = ctypes.c_void_p
_SSL.SSL_CTX_free.argtypes = [ctypes.c_void_p]
_SSL.SSL_CTX_set_cipher_list.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
_SSL.SSL_CTX_set_psk_client_callback.argtypes = [ctypes.c_void_p, PSK_CB]
_SSL.SSL_CTX_set_psk_client_callback.restype = None
_SSL.SSL_CTX_set_security_level.argtypes = [ctypes.c_void_p, ctypes.c_int]
_SSL.SSL_CTX_set_security_level.restype = None
_SSL.SSL_CTX_set_options.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
_SSL.SSL_CTX_set_options.restype = ctypes.c_uint64
_SSL.SSL_new.argtypes = [ctypes.c_void_p]
_SSL.SSL_new.restype = ctypes.c_void_p
_SSL.SSL_free.argtypes = [ctypes.c_void_p]
_SSL.SSL_set_bio.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
_SSL.SSL_ctrl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
_SSL.SSL_ctrl.restype = ctypes.c_long
_SSL.SSL_connect.argtypes = [ctypes.c_void_p]
_SSL.SSL_connect.restype = ctypes.c_int
_SSL.SSL_write.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
_SSL.SSL_write.restype = ctypes.c_int
_SSL.SSL_shutdown.argtypes = [ctypes.c_void_p]
_SSL.SSL_get_error.argtypes = [ctypes.c_void_p, ctypes.c_int]
_SSL.SSL_get_error.restype = ctypes.c_int
_SSL.SSL_get_version.argtypes = [ctypes.c_void_p]
_SSL.SSL_get_version.restype = ctypes.c_char_p

_CRYPTO.BIO_new_dgram.argtypes = [ctypes.c_int, ctypes.c_int]
_CRYPTO.BIO_new_dgram.restype = ctypes.c_void_p
_CRYPTO.BIO_ADDR_new.restype = ctypes.c_void_p
_CRYPTO.BIO_ADDR_free.argtypes = [ctypes.c_void_p]
# BIO_ADDR is opaque in OpenSSL 1.1+, so the peer must be built through
# BIO_ADDR_rawmake rather than handing BIO_ctrl a bare struct sockaddr.
_CRYPTO.BIO_ADDR_rawmake.argtypes = [
    ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ushort
]
_CRYPTO.BIO_ADDR_rawmake.restype = ctypes.c_int
_CRYPTO.BIO_ctrl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
_CRYPTO.BIO_ctrl.restype = ctypes.c_long
_CRYPTO.ERR_error_string_n.argtypes = [ctypes.c_ulong, ctypes.c_char_p, ctypes.c_size_t]
_CRYPTO.ERR_get_error.restype = ctypes.c_ulong


def _errors() -> str:
    msgs = []
    while True:
        code = _CRYPTO.ERR_get_error()
        if not code:
            break
        buf = ctypes.create_string_buffer(256)
        _CRYPTO.ERR_error_string_n(code, buf, 256)
        msgs.append(buf.value.decode(errors="replace"))
    return "; ".join(msgs) or "no openssl error queue entry"


class DTLSPSKSocket:
    """A connected DTLS-PSK session. One send() == one datagram."""

    def __init__(self, host: str, port: int, identity: bytes, psk: bytes,
                 timeout: float = 5.0, mtu: int = 1400):
        self.host, self.port = host, port
        self._ctx = _SSL.SSL_CTX_new(_SSL.DTLS_client_method())
        if not self._ctx:
            raise RuntimeError(f"SSL_CTX_new failed: {_errors()}")

        _SSL.SSL_CTX_set_security_level(self._ctx, 0)  # PSK lacks forward secrecy
        if _SSL.SSL_CTX_set_cipher_list(self._ctx, CIPHERS) != 1:
            raise RuntimeError(f"no PSK cipher available: {_errors()}")
        _SSL.SSL_CTX_set_options(self._ctx, SSL_OP_NO_QUERY_MTU)

        def _psk_cb(_ssl, _hint, out_identity, max_id, out_psk, max_psk):
            if len(identity) + 1 > max_id or len(psk) > max_psk:
                return 0
            ctypes.memmove(out_identity, identity + b"\0", len(identity) + 1)
            ctypes.memmove(out_psk, psk, len(psk))
            return len(psk)

        # Keep a reference alive for the lifetime of the context, or the
        # trampoline gets collected and OpenSSL calls into freed memory.
        self._cb = PSK_CB(_psk_cb)
        _SSL.SSL_CTX_set_psk_client_callback(self._ctx, self._cb)

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Short read timeout so a lost handshake datagram surfaces as
        # WANT_READ quickly and the retransmit timer below can fire.
        self._sock.settimeout(0.5)
        self._sock.connect((host, port))

        bio = _CRYPTO.BIO_new_dgram(self._sock.fileno(), BIO_NOCLOSE)
        if not bio:
            raise RuntimeError(f"BIO_new_dgram failed: {_errors()}")
        self._peer = self._bio_addr()
        _CRYPTO.BIO_ctrl(bio, BIO_CTRL_DGRAM_SET_CONNECTED, 0, self._peer)

        self._ssl = _SSL.SSL_new(self._ctx)
        if not self._ssl:
            raise RuntimeError(f"SSL_new failed: {_errors()}")
        _SSL.SSL_set_bio(self._ssl, bio, bio)
        _SSL.SSL_ctrl(self._ssl, DTLS_CTRL_SET_LINK_MTU, mtu, None)
        self._handshake(timeout)

    def _bio_addr(self) -> ctypes.c_void_p:
        addr = _CRYPTO.BIO_ADDR_new()
        if not addr:
            raise RuntimeError("BIO_ADDR_new failed")
        raw = socket.inet_aton(socket.gethostbyname(self.host))
        if _CRYPTO.BIO_ADDR_rawmake(
            addr, socket.AF_INET, raw, len(raw), socket.htons(self.port)
        ) != 1:
            _CRYPTO.BIO_ADDR_free(addr)
            raise RuntimeError(f"BIO_ADDR_rawmake failed: {_errors()}")
        return ctypes.c_void_p(addr)

    def _handshake(self, timeout: float) -> None:
        """Drive SSL_connect, servicing DTLS retransmission timeouts."""
        deadline = time.monotonic() + timeout
        while True:
            ret = _SSL.SSL_connect(self._ssl)
            if ret == 1:
                return
            err = _SSL.SSL_get_error(self._ssl, ret)
            if err not in (SSL_ERROR_WANT_READ, SSL_ERROR_WANT_WRITE):
                detail = _errors()
                self.close()
                raise RuntimeError(
                    f"DTLS handshake failed (SSL_get_error={err}): {detail}"
                )
            if time.monotonic() >= deadline:
                self.close()
                raise RuntimeError("DTLS handshake timed out")
            # Resend the last flight if the bridge dropped it.
            _SSL.SSL_ctrl(self._ssl, DTLS_CTRL_HANDLE_TIMEOUT, 0, None)

    @property
    def version(self) -> str:
        v = _SSL.SSL_get_version(self._ssl)
        return v.decode() if v else "?"

    def send(self, payload: bytes) -> int:
        n = _SSL.SSL_write(self._ssl, payload, len(payload))
        if n <= 0:
            raise RuntimeError(
                f"SSL_write failed (SSL_get_error="
                f"{_SSL.SSL_get_error(self._ssl, n)}): {_errors()}"
            )
        return n

    def close(self) -> None:
        if getattr(self, "_ssl", None):
            try:
                _SSL.SSL_shutdown(self._ssl)
            except Exception:
                pass
            _SSL.SSL_free(self._ssl)
            self._ssl = None
        if getattr(self, "_ctx", None):
            _SSL.SSL_CTX_free(self._ctx)
            self._ctx = None
        if getattr(self, "_sock", None):
            self._sock.close()
            self._sock = None
        if getattr(self, "_peer", None):
            _CRYPTO.BIO_ADDR_free(self._peer)
            self._peer = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

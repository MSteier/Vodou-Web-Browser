"""Keep a small secret encrypted while it sits in RAM.

The vault re-encrypts every password under an ephemeral per-session key
(see vault.py). That key itself used to live in RAM as plaintext for as long
as the vault was unlocked, so a memory dump of Vodou yielded the key and the
ciphertext side by side. `SealedKey` closes that gap: the key stays encrypted
and is unsealed only for the instant an encrypt/decrypt needs it.

  Windows   CryptProtectMemory(CRYPTPROTECTMEMORY_SAME_PROCESS). Windows
            holds the wrapping key, and only this process can unseal the
            buffer. Crash dumps, the pagefile and other processes' memory
            scrapers see ciphertext.
  Elsewhere No equivalent OS facility, so the secret is kept in a wipeable
            bytearray. Same exposure as before this module existed; no
            regression, no gain.

Honest limits: Python's crypto calls copy the key into immutable `bytes`
objects that can't be wiped, so each unseal leaves a short-lived copy until
garbage collection reuses that memory. Code running *inside* Vodou can call
the same unseal. This shrinks the window; it doesn't make memory forensics
impossible.
"""

from __future__ import annotations

import ctypes
import sys
from contextlib import contextmanager
from typing import Iterator

_BLOCK = 16          # CRYPTPROTECTMEMORY_BLOCK_SIZE: size must be a multiple
_SAME_PROCESS = 0x0  # CRYPTPROTECTMEMORY_SAME_PROCESS

if sys.platform == "win32":
    from ctypes import wintypes

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    for _fn in (_crypt32.CryptProtectMemory, _crypt32.CryptUnprotectMemory):
        _fn.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        _fn.restype = wintypes.BOOL
else:
    _crypt32 = None


def _call(fn, buf) -> None:
    if not fn(buf, len(buf), _SAME_PROCESS):
        raise ctypes.WinError(ctypes.get_last_error())


def _wipe(data: bytearray) -> None:
    if data:
        ctypes.memset((ctypes.c_char * len(data)).from_buffer(data), 0,
                      len(data))


class SealedKey:
    """A secret held encrypted in memory; read it only via `unsealed()`."""

    def __init__(self, secret: bytes | bytearray):
        self._len = len(secret)
        if _crypt32 is not None:
            padded = self._len + (-self._len % _BLOCK) or _BLOCK
            self._buf = ctypes.create_string_buffer(padded)
            ctypes.memmove(self._buf, bytes(secret), self._len)
            _call(_crypt32.CryptProtectMemory, self._buf)
        else:
            self._buf = bytearray(secret)
        if isinstance(secret, bytearray):
            _wipe(secret)   # the caller's copy is ours now

    @contextmanager
    def unsealed(self) -> Iterator[bytearray]:
        """Yield a plaintext copy, wiped when the `with` block ends.

        The sealed buffer is re-encrypted before the copy is handed out, so
        the in-place plaintext exists only for one memmove.
        """
        if self._buf is None:
            raise RuntimeError("SealedKey was wiped")
        out = bytearray(self._len)
        if _crypt32 is not None:
            _call(_crypt32.CryptUnprotectMemory, self._buf)
            try:
                dst = (ctypes.c_char * self._len).from_buffer(out)
                ctypes.memmove(dst, self._buf, self._len)
                del dst
            finally:
                _call(_crypt32.CryptProtectMemory, self._buf)
        else:
            out[:] = self._buf
        try:
            yield out
        finally:
            _wipe(out)

    def wipe(self) -> None:
        """Zero the sealed buffer and make this key unusable."""
        if self._buf is None:
            return
        if _crypt32 is not None:
            ctypes.memset(self._buf, 0, len(self._buf))
        else:
            _wipe(self._buf)
        self._buf = None

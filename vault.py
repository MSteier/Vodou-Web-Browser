"""Encrypted password vault.

Storage format (JSON on disk):
    {
      "kdf": "scrypt", "n": 32768, "r": 8, "p": 1,
      "salt": "<base64>",
      "data": "<base64 Fernet token of JSON entry list>"
    }

The Fernet key is derived from the master password with scrypt (memory-hard),
so the file is useless without the master password. Nothing is ever written
to disk unencrypted.

Defence in depth in memory: while the vault is unlocked, passwords are NOT
kept as plaintext. Each password is re-encrypted under a random, ephemeral
per-session key and only decrypted at the instant it is needed (fill, copy,
edit, capture comparison). `entries()` therefore returns metadata with blank
password fields; callers must ask for a specific secret via `reveal(index)`.
This shrinks the window in which any plaintext password exists in RAM.

Caveat: Python strings are immutable and cannot be wiped, so a decrypted
password lingers until garbage-collected, and the session key itself lives in
RAM while unlocked. This reduces exposure; it does not make memory forensics
impossible.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import string
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from authenticator import Authenticator, AuthenticatorError
from memseal import SealedKey


VAULT_DIR = Path.home() / ".vodou"
VAULT_FILE = VAULT_DIR / "vault.dat"
# Config dir used by earlier versions; migrated on startup (see main.py).
LEGACY_VAULT_DIR = Path.home() / ".privacy_browser"

# OWASP-recommended interactive scrypt parameters (~128 MB, ~1 s to derive).
# Older vaults created with weaker parameters still unlock: the parameters
# actually used are read from the vault file and preserved on save.
SCRYPT_N = 2 ** 17
SCRYPT_R = 8
SCRYPT_P = 1

# HKDF context string binding the mixed key to this purpose/version.
_FACTOR_INFO = b"vodou-vault-factor-v2"
# AES-GCM additional-authenticated-data for wrapping the factor secret.
_WRAP_AAD = b"vodou-factor-wrap"


class WrongMasterPassword(Exception):
    pass


class VaultLocked(Exception):
    pass


class VaultCorrupted(Exception):
    """The vault file is malformed, truncated, or tampered with."""


class SecondFactorRequired(Exception):
    """The vault has a security key enrolled but none was supplied."""


class SecondFactorFailed(Exception):
    """A security key was supplied but couldn't satisfy the vault.

    Either no enrolled key was present, or the present key's wrapped copy of
    the factor secret didn't decrypt. Distinct from WrongMasterPassword so the
    UI can tell "tap your key" apart from "that password is wrong".
    """


@dataclass
class Entry:
    site: str          # bare domain, e.g. "github.com"
    username: str
    password: str
    notes: str = ""
    # ISO date the entry was last added/updated (add()/update()/add_many()
    # stamp this themselves — it's system-managed, not user-editable, the
    # same way a security key's "added" date is). Blank for entries saved
    # before this field existed; never treated as an error.
    updated: str = ""


def _scrypt_raw(master: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    """The 32 raw bytes scrypt derives from the master password."""
    kdf = Scrypt(salt=salt, length=32, n=n, r=r, p=p)
    return kdf.derive(master.encode("utf-8"))


def _fernet_key(scrypt_raw: bytes, factor_secret: bytes | None) -> bytes:
    """The Fernet key that actually encrypts the vault.

    With no security key enrolled this is exactly the historical key —
    base64(scrypt) — so every existing password-only vault keeps opening
    unchanged. With a factor enrolled, the scrypt output is combined with the
    key-held factor secret through HKDF, so the file needs BOTH the password
    and a present, enrolled security key.
    """
    if factor_secret is None:
        return base64.urlsafe_b64encode(scrypt_raw)
    okm = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=_FACTOR_INFO).derive(scrypt_raw + factor_secret)
    return base64.urlsafe_b64encode(okm)


def _wrap(secret_key: bytes, plaintext: bytes) -> bytes:
    """Seal `plaintext` under a security key's hmac-secret (AES-GCM)."""
    aes = AESGCM(secret_key)
    nonce = secrets.token_bytes(12)
    return nonce + aes.encrypt(nonce, plaintext, _WRAP_AAD)


def _unwrap(secret_key: bytes, blob: bytes) -> bytes:
    """Reverse _wrap; raises on the wrong key or a tampered blob."""
    aes = AESGCM(secret_key)
    return aes.decrypt(blob[:12], blob[12:], _WRAP_AAD)


def _today_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def normalize_site(site: str) -> str:
    site = site.strip().lower()
    for prefix in ("https://", "http://"):
        if site.startswith(prefix):
            site = site[len(prefix):]
    site = site.split("/")[0]
    if site.startswith("www."):
        site = site[4:]
    return site


class Vault:
    def __init__(self, path: Path = VAULT_FILE):
        self.path = path
        self._fernet: Fernet | None = None       # at-rest key (master-derived)
        self._key: bytes | None = None           # same key, raw, for rekeying
        # Ephemeral in-memory key, itself sealed in RAM (see memseal.py).
        self._session: SealedKey | None = None
        # Metadata only: the `password` field of every entry here is "".
        self._entries: list[Entry] = []
        # Parallel to _entries: each password sealed under the session key.
        self._secrets: list[bytes] = []
        # KDF parameters the current key was derived with. Saves MUST write
        # these (not the module constants), or a parameter bump would write
        # metadata that no longer matches the key and brick the vault.
        self._kdf: tuple[int, int, int] = (SCRYPT_N, SCRYPT_R, SCRYPT_P)
        # Optional hardware second factor (see authenticator.py). When any
        # security key is enrolled, _factor_secret holds the random secret V
        # that all enrolled keys wrap and the file key mixes in; _hmac_salt is
        # the public per-vault salt each key's hmac-secret is computed over;
        # _authenticators is the persistent list of wrapped copies.
        self._pw_raw: bytes | None = None        # scrypt(current password)
        self._factor_secret: bytes | None = None  # V, set iff a key enrolled
        self._hmac_salt: bytes | None = None
        self._authenticators: list[dict] = []
        # Optional single proxy credential (username, password), stored as its
        # own encrypted blob section — deliberately NOT a login Entry, so it
        # never appears in the password list or shifts entry indices. Present
        # in the file only when set, so a vault without one keeps its historical
        # shape. Re-encrypted under the current key on every _save, so it
        # survives master-password changes and security-key enrol/removal.
        self._proxy_cred: tuple[str, str] | None = None

    # -- state ---------------------------------------------------------

    def exists(self) -> bool:
        return self.path.exists()

    @property
    def unlocked(self) -> bool:
        return self._fernet is not None

    @property
    def factor_enrolled(self) -> bool:
        """True while unlocked if at least one security key is enrolled."""
        return bool(self._authenticators)

    def lock(self) -> None:
        self._fernet = None
        self._key = None
        if self._session is not None:
            self._session.wipe()
        self._session = None
        self._entries = []
        self._secrets = []
        self._pw_raw = None
        self._factor_secret = None
        self._hmac_salt = None
        self._authenticators = []
        self._proxy_cred = None

    def file_has_factor(self) -> bool:
        """Peek the on-disk file: does unlocking it need a security key?

        Read before prompting so the UI knows to involve a key. Never
        decrypts; a malformed file simply reports False and the real error
        surfaces from unlock().
        """
        try:
            blob = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        factor = blob.get("factor")
        return bool(factor and factor.get("authenticators"))

    # -- in-memory secret sealing ----------------------------------------

    def _new_session(self) -> None:
        """Replace the per-session key with a fresh one, sealed in RAM."""
        if self._session is not None:
            self._session.wipe()
        self._session = SealedKey(Fernet.generate_key())

    def _seal(self, plaintext: str) -> bytes:
        # The session key is unsealed only for the duration of this call.
        with self._session.unsealed() as key:
            return Fernet(key).encrypt(plaintext.encode("utf-8"))

    def _open(self, token: bytes) -> str:
        with self._session.unsealed() as key:
            return Fernet(key).decrypt(token).decode("utf-8")

    def _ingest(self, full_entries: list[Entry]) -> None:
        """Take plaintext entries, seal each password, keep metadata blank."""
        self._entries = []
        self._secrets = []
        for e in full_entries:
            self._secrets.append(self._seal(e.password))
            self._entries.append(
                Entry(site=e.site, username=e.username, password="",
                      notes=e.notes, updated=e.updated))

    @staticmethod
    def _meta_copy(entry: Entry) -> Entry:
        return Entry(site=entry.site, username=entry.username,
                     password="", notes=entry.notes, updated=entry.updated)

    # -- create / unlock -------------------------------------------------

    def create(self, master: str) -> None:
        if self.path.exists():
            raise FileExistsError(
                f"Refusing to overwrite existing vault at {self.path}")
        salt = secrets.token_bytes(16)
        self._kdf = (SCRYPT_N, SCRYPT_R, SCRYPT_P)
        pw_raw = _scrypt_raw(master, salt, *self._kdf)
        # A brand-new vault is always password-only; a security key is added
        # afterwards via enroll_authenticator().
        self._factor_secret = None
        self._hmac_salt = None
        self._authenticators = []
        self._pw_raw = pw_raw
        self._key = _fernet_key(pw_raw, None)
        self._fernet = Fernet(self._key)
        self._new_session()
        self._salt = salt
        self._entries = []
        self._secrets = []
        self._save()

    def destroy(self) -> None:
        """Irrecoverably delete the on-disk vault and lock this instance.

        Used only by the explicit "start over" flow, for when the master
        password is forgotten. There is deliberately no recovery path: the
        stored logins are encrypted under the forgotten password and cannot
        be read without it, so the file is simply removed. The caller is
        then free to create() a fresh, empty vault.
        """
        self.lock()
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def unlock(self, master: str,
               authenticator: Authenticator | None = None) -> None:
        try:
            blob = json.loads(self.path.read_text(encoding="utf-8"))
            salt = base64.b64decode(blob["salt"])
            data = base64.b64decode(blob["data"])
            kdf = (int(blob["n"]), int(blob["r"]), int(blob["p"]))
        except (KeyError, ValueError, TypeError) as error:
            raise VaultCorrupted(
                f"vault file is malformed or unreadable ({error})")

        # Bound the KDF parameters BEFORE deriving: a tampered file with a
        # huge n would otherwise make scrypt allocate unbounded memory
        # (128 * n * r bytes) the moment the master password is entered.
        n, r, p = kdf
        if not (1024 <= n <= 2 ** 22 and n & (n - 1) == 0
                and 1 <= r <= 32 and 1 <= p <= 16
                and 128 * n * r <= 512 * 2 ** 20
                and 8 <= len(salt) <= 64):
            raise VaultCorrupted(
                "vault KDF parameters are out of bounds — the file may "
                "have been tampered with")

        hmac_salt, authenticators = self._parse_factor(blob)
        # A file with an enrolled key cannot be opened by password alone: fail
        # closed before deriving anything if no key was supplied.
        if authenticators and authenticator is None:
            raise SecondFactorRequired()

        factor_secret = None
        if authenticators:
            factor_secret = self._recover_factor_secret(
                authenticator, hmac_salt, authenticators)

        pw_raw = _scrypt_raw(master, salt, *kdf)
        key = _fernet_key(pw_raw, factor_secret)
        fernet = Fernet(key)
        try:
            raw = fernet.decrypt(data)
        except InvalidToken:
            raise WrongMasterPassword()
        self._fernet = fernet
        self._key = key
        self._pw_raw = pw_raw
        self._factor_secret = factor_secret
        self._hmac_salt = hmac_salt
        self._authenticators = authenticators
        self._new_session()
        self._salt = salt
        self._kdf = kdf
        self._ingest([Entry(**e) for e in json.loads(raw)])
        self._proxy_cred = self._decrypt_proxy(blob.get("proxy"))

    def _decrypt_proxy(self, token: str | None) -> tuple[str, str] | None:
        """Decrypt the optional proxy-credential section, or None. A malformed
        or wrong-key section is treated as absent (fail-closed) rather than
        raising, so it can never block unlocking the actual logins."""
        if not token:
            return None
        try:
            raw = self._fernet.decrypt(base64.b64decode(token))
            obj = json.loads(raw)
            return str(obj["u"]), str(obj["p"])
        except (InvalidToken, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def _parse_factor(blob: dict) -> tuple[bytes | None, list[dict]]:
        """Read the optional factor section into (hmac_salt, records)."""
        factor = blob.get("factor")
        if not factor:
            return None, []
        try:
            hmac_salt = base64.b64decode(factor["hmac_salt"])
            records = []
            for a in factor["authenticators"]:
                records.append({
                    "cred_id": base64.b64decode(a["cred_id"]),
                    "wrap": base64.b64decode(a["wrap"]),
                    "label": str(a.get("label", "")),
                    "added": str(a.get("added", "")),
                })
        except (KeyError, ValueError, TypeError) as error:
            raise VaultCorrupted(
                f"vault security-key metadata is malformed ({error})")
        return hmac_salt, records

    @staticmethod
    def _recover_factor_secret(authenticator: Authenticator, hmac_salt: bytes,
                               records: list[dict]) -> bytes:
        """Use the present security key to unwrap the shared factor secret."""
        cred_ids = [r["cred_id"] for r in records]
        try:
            used_id, hmac_secret = authenticator.get_assertion(
                cred_ids, hmac_salt)
        except AuthenticatorError as error:
            raise SecondFactorFailed(str(error))
        for record in records:
            if record["cred_id"] == used_id:
                try:
                    return _unwrap(hmac_secret, record["wrap"])
                except Exception:  # InvalidTag etc. — wrong/tampered wrap
                    raise SecondFactorFailed(
                        "the security key did not match this vault")
        raise SecondFactorFailed(
            "the security key is not enrolled in this vault")

    def change_master_password(self, current: str, new: str) -> None:
        """Re-encrypt the vault under a key derived from a new master.

        The current master password must be re-entered and is verified
        (constant-time) against the key the vault was unlocked with, so a
        walk-up attacker at an unlocked vault can't silently take it over.
        Rekeying uses a fresh random salt and today's recommended scrypt
        parameters, so an old vault is also upgraded in passing.
        """
        self._verify_master(current)
        self._salt = secrets.token_bytes(16)
        self._kdf = (SCRYPT_N, SCRYPT_R, SCRYPT_P)
        # Changing the password only re-derives the scrypt half; the security
        # keys and the factor secret they wrap are untouched, so an enrolled
        # vault stays enrolled across a password change.
        self._pw_raw = _scrypt_raw(new, self._salt, *self._kdf)
        self._key = _fernet_key(self._pw_raw, self._factor_secret)
        self._fernet = Fernet(self._key)
        self._save()

    def _verify_master(self, master: str) -> None:
        """Re-check the master password (constant-time) against the key the
        vault was unlocked with. Guards changes that alter how the vault is
        opened, so a walk-up attacker at an unlocked vault can't make them."""
        self._require_unlocked()
        if not secrets.compare_digest(
                _scrypt_raw(master, self._salt, *self._kdf), self._pw_raw):
            raise WrongMasterPassword()

    # -- second factor (security keys) -----------------------------------

    def enroll_authenticator(self, authenticator: Authenticator,
                             label: str = "", *, master: str) -> None:
        """Register a security key as a second factor for this vault.

        The first key enrolled generates the shared factor secret and re-keys
        the vault so the file now needs password + key; each further key adds
        another wrapped copy of that secret (a backup). The user is prompted
        to tap their key during make_credential(). The master password must
        be re-entered, or someone at an unlocked vault could enroll their own
        key and lock the owner out.
        """
        self._verify_master(master)
        first = self._factor_secret is None
        if first:
            self._factor_secret = secrets.token_bytes(32)
            self._hmac_salt = secrets.token_bytes(32)
        cred_id, hmac_secret = authenticator.make_credential(self._hmac_salt)
        if any(r["cred_id"] == cred_id for r in self._authenticators):
            raise ValueError("that security key is already enrolled")
        self._authenticators.append({
            "cred_id": cred_id,
            "wrap": _wrap(hmac_secret, self._factor_secret),
            "label": label,
            "added": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        })
        # Re-key: enabling the factor (or just re-affirming it) means the file
        # key now mixes in the factor secret.
        self._key = _fernet_key(self._pw_raw, self._factor_secret)
        self._fernet = Fernet(self._key)
        self._save()

    def remove_authenticator(self, cred_id: bytes, *, master: str) -> None:
        """Un-enroll one security key. Removing the last one disables 2FA.

        When the last key goes, the vault re-keys back to password-only so the
        user isn't locked out with no key left to present. The master password
        must be re-entered, or someone at an unlocked vault could silently
        strip the second factor.
        """
        self._verify_master(master)
        before = len(self._authenticators)
        self._authenticators = [r for r in self._authenticators
                                if r["cred_id"] != cred_id]
        if len(self._authenticators) == before:
            raise ValueError("that security key is not enrolled")
        if not self._authenticators:
            self._factor_secret = None
            self._hmac_salt = None
            self._key = _fernet_key(self._pw_raw, None)
            self._fernet = Fernet(self._key)
        self._save()

    def list_authenticators(self) -> list[dict]:
        """Enrolled keys as display metadata (label, added, short id)."""
        self._require_unlocked()
        return [{"cred_id": r["cred_id"],
                 "label": r["label"],
                 "added": r["added"]}
                for r in self._authenticators]

    # -- entries ---------------------------------------------------------

    def entries(self) -> list[Entry]:
        """All entries as metadata copies — password fields are blank.

        Use reveal(index) to obtain a specific password when actually needed.
        """
        self._require_unlocked()
        return [self._meta_copy(e) for e in self._entries]

    def entries_for_host(self, host: str) -> list[tuple[int, Entry]]:
        """(index, metadata-entry) pairs whose site matches host or a parent.

        The index lets the caller reveal(index) the password on demand.
        """
        self._require_unlocked()
        host = host.lower()
        matches = []
        for i, e in enumerate(self._entries):
            site = normalize_site(e.site)
            if host == site or host.endswith("." + site):
                matches.append((i, self._meta_copy(e)))
        return matches

    def reveal(self, index: int) -> str:
        """Decrypt and return one password, on demand, at point of use."""
        self._require_unlocked()
        return self._open(self._secrets[index])

    # -- proxy credential (single, out-of-band) --------------------------

    def set_proxy_credential(self, username: str, password: str) -> None:
        """Store the one proxy username/password, encrypted in the vault."""
        self._require_unlocked()
        self._proxy_cred = (username, password)
        self._save()

    def clear_proxy_credential(self) -> None:
        """Forget any stored proxy credential."""
        self._require_unlocked()
        if self._proxy_cred is not None:
            self._proxy_cred = None
            self._save()

    def proxy_credential(self) -> tuple[str, str] | None:
        """The stored (username, password), or None. Requires an unlocked vault
        since it is encrypted at rest like everything else here."""
        self._require_unlocked()
        return self._proxy_cred

    def file_has_proxy_credential(self) -> bool:
        """Peek the on-disk file: is a proxy credential stored? Never decrypts,
        so it works while locked — lets the UI say one is saved without it."""
        try:
            blob = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return bool(blob.get("proxy"))

    def add(self, entry: Entry) -> None:
        self._require_unlocked()
        entry.site = normalize_site(entry.site)
        entry.updated = _today_stamp()
        self._secrets.append(self._seal(entry.password))
        self._entries.append(self._meta_copy(entry))
        self._save()

    def add_many(self, new_entries: list[Entry]) -> int:
        """Bulk add (imports): seal everything, then ONE re-encrypt + disk
        write — per-entry add() would rewrite the whole vault n times."""
        self._require_unlocked()
        stamp = _today_stamp()
        for entry in new_entries:
            entry.site = normalize_site(entry.site)
            entry.updated = stamp
            self._secrets.append(self._seal(entry.password))
            self._entries.append(self._meta_copy(entry))
        if new_entries:
            self._save()
        return len(new_entries)

    def update(self, index: int, entry: Entry) -> None:
        self._require_unlocked()
        entry.site = normalize_site(entry.site)
        entry.updated = _today_stamp()
        self._secrets[index] = self._seal(entry.password)
        self._entries[index] = self._meta_copy(entry)
        self._save()

    def delete(self, index: int) -> None:
        self._require_unlocked()
        del self._entries[index]
        del self._secrets[index]
        self._save()

    def find_duplicate_groups(self) -> list[list[int]]:
        """Indices of entries that are exact duplicates of one another --
        same site, username, AND password. This is a stricter, distinct
        concern from reused passwords (password_strength.group_reused):
        two different logins sharing a password are still two real,
        separate accounts; a duplicate is the same login saved more than
        once, with nothing to distinguish the copies. Returns one list of
        indices per duplicate group (2+ members) in vault order -- the
        first index in each is the copy remove_duplicates() would keep.
        Read-only; takes no action."""
        self._require_unlocked()
        groups: dict[tuple[str, str, str], list[int]] = {}
        for i, entry in enumerate(self._entries):
            key = (entry.site, entry.username, self._open(self._secrets[i]))
            groups.setdefault(key, []).append(i)
        return [indices for indices in groups.values() if len(indices) > 1]

    def remove_duplicates(self) -> int:
        """Delete every duplicate entry found by find_duplicate_groups(),
        keeping the first (oldest) copy of each group. Any notes on a
        removed copy are folded into the kept entry's (only if they add
        text not already there), so a duplicate that picked up its own
        notes doesn't silently lose them. One re-encrypt + disk write for
        the whole cleanup, not one per removed entry -- same reasoning as
        add_many(). Returns how many entries were removed."""
        self._require_unlocked()
        groups = self.find_duplicate_groups()
        if not groups:
            return 0
        to_remove: set[int] = set()
        for keep, *rest in groups:
            notes = [self._entries[keep].notes] if self._entries[keep].notes \
                else []
            for i in rest:
                note = self._entries[i].notes
                if note and note not in notes:
                    notes.append(note)
                to_remove.add(i)
            self._entries[keep].notes = "\n".join(notes)
        for i in sorted(to_remove, reverse=True):
            del self._entries[i]
            del self._secrets[i]
        self._save()
        return len(to_remove)

    # -- internals -------------------------------------------------------

    def _require_unlocked(self) -> None:
        if self._fernet is None:
            raise VaultLocked()

    @staticmethod
    def _lock_down_windows_acl(path: Path) -> None:
        """Best-effort: deny every other local account access to `path`.

        secure_config_dir() treats ~/.vodou's ACL on Windows as a no-op,
        trusting the profile's inherited ACL — not guaranteed on a shared or
        kiosk machine, or a profile restored from another one. Strip
        inherited entries on the vault file itself and grant only the
        current user, matching the POSIX chmod(0o600) below: the file holds
        the scrypt salt and Fernet ciphertext an offline attack needs.
        """
        import subprocess

        domain = os.environ.get("USERDOMAIN", "")
        user = os.environ.get("USERNAME", "")
        if not user:
            return
        account = f"{domain}\\{user}" if domain else user
        try:
            subprocess.run(
                ["icacls", str(path), "/inheritance:r",
                 "/grant:r", f"{account}:F"],
                capture_output=True, timeout=5, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass

    def _save(self) -> None:
        self._require_unlocked()
        # Re-materialize full entries (passwords decrypted) only transiently
        # here, to build the single on-disk blob, then let them be collected.
        full = [
            asdict(Entry(site=e.site, username=e.username,
                         password=self._open(self._secrets[i]),
                         notes=e.notes, updated=e.updated))
            for i, e in enumerate(self._entries)]
        raw = json.dumps(full).encode("utf-8")
        n, r, p = self._kdf
        blob = {
            "kdf": "scrypt",
            "n": n,
            "r": r,
            "p": p,
            "salt": base64.b64encode(self._salt).decode("ascii"),
            "data": base64.b64encode(self._fernet.encrypt(raw)).decode("ascii"),
        }
        # Only stamp the format version and factor section when a security key
        # is actually enrolled, so a password-only vault stays byte-for-byte
        # the historical shape and older builds keep reading it.
        # Optional proxy credential: its own encrypted section, only written
        # when one is set (so a vault without a proxy password stays the
        # historical shape and older builds keep reading it).
        if self._proxy_cred is not None:
            u, p = self._proxy_cred
            payload = json.dumps({"u": u, "p": p}).encode("utf-8")
            blob["proxy"] = base64.b64encode(
                self._fernet.encrypt(payload)).decode("ascii")
        if self._authenticators:
            blob["version"] = 2
            blob["factor"] = {
                "hmac_salt": base64.b64encode(self._hmac_salt).decode("ascii"),
                "authenticators": [
                    {"cred_id": base64.b64encode(r["cred_id"]).decode("ascii"),
                     "wrap": base64.b64encode(r["wrap"]).decode("ascii"),
                     "label": r["label"],
                     "added": r["added"]}
                    for r in self._authenticators],
            }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(blob), encoding="utf-8")
        # Narrow the mode BEFORE the rename, so the live vault file is never
        # momentarily world-readable. The contents are encrypted either way;
        # this denies other local accounts the salt and ciphertext they would
        # need to mount an offline attack on the master password.
        if os.name == "posix":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        else:
            self._lock_down_windows_acl(tmp)
        tmp.replace(self.path)


# Matches the character-type toggles and punctuation set of the reference
# generator (Password_Generator.html) that this vault's "Generate Strong
# Password" dialog is modeled on.
GENERATOR_PUNCTUATION = "!@#$%^&*()-_=+[]{}|;:,.<>?/~`"


def generate_password(length: int = 20, *, letters: bool = True,
                      numbers: bool = True, symbols: bool = True) -> str:
    """A random password from `secrets` (CSPRNG), with the same three
    independently-toggleable character types as the reference generator:
    letters (mixed-case a-z/A-Z), numbers, and punctuation. At least one
    type must stay enabled. Strengthens the reference's plain uniform draw
    slightly: the result is guaranteed to contain at least one character
    from each ENABLED type, so a short password can't land all in one
    class by chance."""
    if not (letters or numbers or symbols):
        raise ValueError("at least one character type must be enabled")
    alphabet = ""
    if letters:
        alphabet += string.ascii_letters
    if numbers:
        alphabet += string.digits
    if symbols:
        alphabet += GENERATOR_PUNCTUATION
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if ((not letters or (any(c.islower() for c in pw)
                             and any(c.isupper() for c in pw)))
                and (not numbers or any(c.isdigit() for c in pw))
                and (not symbols
                     or any(c in GENERATOR_PUNCTUATION for c in pw))):
            return pw

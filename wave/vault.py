"""Encrypted key vault.

Every API key is encrypted with AES-GCM. The AES key comes from the WAVE
password with scrypt. Nothing is stored in plain text.

Rules:
- A key is never written outside data/vault.json.
- A key is never printed in full, logged or put in an error.
- A wrong password cannot open the vault. AES-GCM refuses it.
"""

import base64
import hashlib
import json
import os
import stat
import time

from . import config

VAULT_VERSION = 1


class VaultError(Exception):
    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


class VaultLocked(VaultError):
    """The password does not open this vault."""


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        return AESGCM
    except ImportError:
        raise VaultError(
            "Encryption library nahi hai, UD sir.",
            "python -m pip install cryptography",
        )


def exists():
    return config.VAULT_FILE.exists()


def mask(key):
    """Short, safe display of a key. Never the full key."""
    key = key or ""
    if len(key) <= 8:
        return "****"
    return "{0}...{1}".format(key[:3], key[-4:])


def _new_kdf():
    salt = os.urandom(config.SALT_BYTES)
    return {
        "algo": "scrypt",
        "salt": salt.hex(),
        "n": config.SCRYPT_N,
        "r": config.SCRYPT_R,
        "p": config.SCRYPT_P,
        "dklen": config.SCRYPT_DKLEN,
    }


def _derive(password, kdf):
    if not password:
        raise VaultLocked("Password nahi mila, vault band hai.")
    salt = bytes.fromhex(kdf["salt"])
    raw = password.encode("utf-8")
    if kdf.get("algo", "scrypt") == "scrypt":
        return hashlib.scrypt(
            raw,
            salt=salt,
            n=int(kdf.get("n", config.SCRYPT_N)),
            r=int(kdf.get("r", config.SCRYPT_R)),
            p=int(kdf.get("p", config.SCRYPT_P)),
            dklen=int(kdf.get("dklen", config.SCRYPT_DKLEN)),
        )
    raise VaultError("Vault ka format samajh nahi aaya.")


def _empty():
    return {"version": VAULT_VERSION, "kdf": _new_kdf(), "keys": {}}


def _read():
    if not exists():
        return _empty()
    try:
        with open(config.VAULT_FILE, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        raise VaultError(
            "vault.json padha nahi ja saka. File kharab hai.",
            "vault.json ko delete karo, phir `python -m wave api add`",
        ) from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("keys"), dict):
        raise VaultError(
            "vault.json ka format galat hai.",
            "vault.json ko delete karo, phir `python -m wave api add`",
        )
    if not isinstance(raw.get("kdf"), dict):
        raise VaultError(
            "vault.json me salt nahi hai.",
            "vault.json ko delete karo, phir `python -m wave api add`",
        )
    return raw


def _write(raw):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = config.VAULT_FILE
    temp = target.with_name(target.name + ".tmp")
    data = json.dumps(raw, indent=2, ensure_ascii=False) + "\n"
    try:
        with open(temp, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(temp, target)
    except OSError as exc:
        raise VaultError(
            "Vault likha nahi ja saka: {0}".format(target),
            "data folder ki permission check karo",
        ) from exc


class Vault:
    """Opens with the WAVE password. Holds keys in memory only."""

    def __init__(self, password):
        self._password = password
        self._raw = _read()
        self._aes = _aesgcm()
        self._key = _derive(password, self._raw["kdf"])
        self._open = False
        self._entries = {}

    def open(self):
        """Decrypt every entry. A wrong password raises VaultLocked."""
        if self._open:
            return self
        entries = {}
        for name, entry in self._raw.get("keys", {}).items():
            plaintext = self._decrypt(name, entry)
            entries[name] = {
                "key": plaintext,
                "model": entry.get("model"),
                "added": entry.get("added"),
            }
        self._entries = entries
        self._open = True
        return self

    def _ensure(self):
        if not self._open:
            self.open()

    def _decrypt(self, provider, entry):
        try:
            nonce = base64.b64decode(entry["nonce"])
            cipher = base64.b64decode(entry["data"])
        except (KeyError, TypeError, ValueError):
            raise VaultError("Vault ka entry kharab hai: {0}".format(provider))
        try:
            plain = self._aes(self._key).decrypt(
                nonce, cipher, provider.encode("utf-8")
            )
        except Exception:
            # InvalidTag means: wrong password, or the file was edited.
            raise VaultLocked(
                "Vault is password se nahi khula, UD sir."
            ) from None
        try:
            return plain.decode("utf-8")
        except UnicodeDecodeError:
            raise VaultError("Vault ka entry padha nahi ja saka: {0}".format(provider))

    def _encrypt(self, provider, plaintext):
        nonce = os.urandom(12)
        cipher = self._aes(self._key).encrypt(
            nonce, plaintext.encode("utf-8"), provider.encode("utf-8")
        )
        return {
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "data": base64.b64encode(cipher).decode("ascii"),
        }

    # -- public API --------------------------------------------------
    def providers(self):
        self._ensure()
        return sorted(self._entries)

    def has(self, provider):
        self._ensure()
        return provider in self._entries

    def key(self, provider):
        self._ensure()
        entry = self._entries.get(provider)
        if not entry:
            raise VaultError(
                "{0} ki key nahi hai, UD sir.".format(provider),
                "python -m wave api add",
            )
        return entry["key"]

    def meta(self, provider):
        self._ensure()
        return self._entries.get(provider) or {}

    def masked(self, provider):
        return mask(self.key(provider))

    def add(self, provider, api_key, model=None):
        if not api_key:
            raise VaultError("Khali key save nahi hoti.")
        self._ensure()
        entry = self._encrypt(provider, api_key)
        entry["model"] = model
        entry["added"] = time.strftime("%Y-%m-%d")
        self._raw.setdefault("keys", {})[provider] = entry
        self._entries[provider] = {
            "key": api_key,
            "model": model,
            "added": entry["added"],
        }
        _write(self._raw)
        return entry

    def remove(self, provider):
        self._ensure()
        if provider not in self._entries:
            raise VaultError("{0} ki key save nahi hai.".format(provider))
        self._raw.get("keys", {}).pop(provider, None)
        self._entries.pop(provider, None)
        _write(self._raw)

    def set_model(self, provider, model):
        self._ensure()
        entry = self._raw.get("keys", {}).get(provider)
        if not entry:
            raise VaultError("{0} ki key save nahi hai.".format(provider))
        entry["model"] = model
        self._entries[provider]["model"] = model
        _write(self._raw)


def rekey(old_password, new_password):
    """Re-encrypt every key after a password change.

    Nothing is written unless every key decrypts with the old password
    and encrypts again with the new one.
    """
    if not exists():
        return False
    opened = Vault(old_password).open()
    entries = dict(opened._entries)
    aes = _aesgcm()

    raw = _empty()
    new_key = _derive(new_password, raw["kdf"])
    fresh = {}
    for name, entry in entries.items():
        nonce = os.urandom(12)
        cipher = aes(new_key).encrypt(
            nonce, entry["key"].encode("utf-8"), name.encode("utf-8")
        )
        fresh[name] = {
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "data": base64.b64encode(cipher).decode("ascii"),
            "model": entry.get("model"),
            "added": entry.get("added"),
        }
    raw["keys"] = fresh
    _write(raw)
    return True

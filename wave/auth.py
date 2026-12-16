"""Password gate for WAVE.

Only a salted hash is stored. There is no recovery copy and no bypass.
Three wrong passwords in a row start a 60 second lockout.
"""

import getpass
import hashlib
import hmac
import os
import sys
import time

from . import config, store

ALGO = "scrypt" if hasattr(hashlib, "scrypt") else "pbkdf2_sha256"


class AuthError(Exception):
    """Base class for gate errors."""


class LockedOut(AuthError):
    def __init__(self, seconds):
        self.seconds = max(1, int(round(seconds)))
        super().__init__("Locked for {0} seconds.".format(self.seconds))


class WrongPassword(AuthError):
    pass


def _derive(password, salt, record):
    """Turn a password plus salt into a hex hash string."""
    raw = password.encode("utf-8")
    algo = record.get("algo", ALGO)

    if algo == "scrypt":
        digest = hashlib.scrypt(
            raw,
            salt=salt,
            n=int(record.get("n", config.SCRYPT_N)),
            r=int(record.get("r", config.SCRYPT_R)),
            p=int(record.get("p", config.SCRYPT_P)),
            dklen=int(record.get("dklen", config.SCRYPT_DKLEN)),
        )
    elif algo == "pbkdf2_sha256":
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            raw,
            salt,
            int(record.get("rounds", config.PBKDF2_ROUNDS)),
            dklen=config.SCRYPT_DKLEN,
        )
    else:
        raise AuthError("Unknown hash method in the data file: {0}".format(algo))

    return digest.hex()


def make_record(password):
    """Build a hash record for a new password."""
    salt = os.urandom(config.SALT_BYTES)
    record = {
        "algo": ALGO,
        "salt": salt.hex(),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if ALGO == "scrypt":
        record.update(
            {
                "n": config.SCRYPT_N,
                "r": config.SCRYPT_R,
                "p": config.SCRYPT_P,
                "dklen": config.SCRYPT_DKLEN,
            }
        )
    else:
        record["rounds"] = config.PBKDF2_ROUNDS

    record["hash"] = _derive(password, salt, record)
    return record


def verify(password, record):
    """True when the password matches the stored hash."""
    if not record or not record.get("hash") or not record.get("salt"):
        return False
    try:
        salt = bytes.fromhex(record["salt"])
        expected = record["hash"]
        got = _derive(password, salt, record)
    except (ValueError, TypeError, AuthError):
        return False
    return hmac.compare_digest(got, expected)


def _ask(prompt):
    """Read a secret. Echo is off on a real terminal, as needed."""
    stdin = sys.stdin
    if stdin is not None and stdin.isatty():
        try:
            return getpass.getpass(prompt)
        except (getpass.GetPassWarning, OSError):
            pass
    try:
        return input(prompt)
    except EOFError:
        raise
    except KeyboardInterrupt:
        raise


def _say(text=""):
    print(text)


def remaining_lock(data):
    """Seconds left on a lockout, or 0."""
    until = data.get("security", {}).get("lock_until", 0) or 0
    try:
        until = float(until)
    except (TypeError, ValueError):
        until = 0.0
    return max(0.0, until - time.time())


def _reset_failures(data):
    data.setdefault("security", {})
    data["security"]["failed_attempts"] = 0
    data["security"]["lock_until"] = 0


def _record_failure(data):
    """Count one wrong password. Return True when the lock just started."""
    security = data.setdefault("security", {})
    attempts = int(security.get("failed_attempts", 0) or 0) + 1
    security["failed_attempts"] = attempts
    locked = attempts >= config.MAX_ATTEMPTS
    if locked:
        security["lock_until"] = time.time() + config.LOCKOUT_SECONDS
    store.save(data)
    return locked


def _lock_message(seconds):
    _say("")
    _say("Too many wrong passwords.")
    _say("Locked for {0} seconds. Please wait, UD sir.".format(int(seconds)))


def _setup(data):
    """First run: ask for a new password twice."""
    _say("")
    _say("First run. Please set a password for WAVE, UD sir.")
    _say("The password is not stored. Only a salted hash is kept.")
    _say("")
    while True:
        first = _ask("New password: ")
        if len(first) < config.MIN_PASSWORD_LEN:
            _say(
                "Too short. Use at least {0} characters.".format(
                    config.MIN_PASSWORD_LEN
                )
            )
            continue
        second = _ask("Again: ")
        if first != second:
            _say("The two passwords are not the same. Try again.")
            continue
        data["auth"] = make_record(first)
        _reset_failures(data)
        store.save(data)
        _say("")
        _say("Password set. Keep it safe, UD sir. WAVE cannot recover it.")
        return data, first


def unlock():
    """Open the gate. Return (data, password) on success.

    The password stays in memory only, so the key vault can use it.
    Raises LockedOut or AuthError. KeyboardInterrupt and EOFError go up.
    """
    data = store.load()

    wait = remaining_lock(data)
    if wait > 0:
        raise LockedOut(wait)

    if not data.get("auth"):
        return _setup(data)

    tries = config.MAX_ATTEMPTS
    while tries > 0:
        password = _ask("Password: ")
        if verify(password, data["auth"]):
            _reset_failures(data)
            store.save(data)
            return data, password

        tries -= 1
        if _record_failure(data):
            raise LockedOut(remaining_lock(data))
        _say("Wrong password, UD sir. {0} {1} left.".format(
            tries, "try" if tries == 1 else "tries"
        ))

    raise LockedOut(remaining_lock(data))


def change_password(data):
    """Ask old password, then new twice. Saves on success.

    Returns the new password, so the vault can be re-encrypted.
    """
    if not data.get("auth"):
        raise AuthError("No password is set yet.")

    wait = remaining_lock(data)
    if wait > 0:
        raise LockedOut(wait)

    for tries in range(config.MAX_ATTEMPTS, 0, -1):
        old = _ask("Old password: ")
        if verify(old, data["auth"]):
            break
        if _record_failure(data):
            raise LockedOut(remaining_lock(data))
        _say("Wrong password, UD sir. {0} {1} left.".format(
            tries - 1, "try" if tries - 1 == 1 else "tries"
        ))
    else:
        raise LockedOut(remaining_lock(data))

    while True:
        first = _ask("New password: ")
        if len(first) < config.MIN_PASSWORD_LEN:
            _say(
                "Too short. Use at least {0} characters.".format(
                    config.MIN_PASSWORD_LEN
                )
            )
            continue
        second = _ask("Again: ")
        if first != second:
            _say("The two passwords are not the same. Try again.")
            continue
        previous = data["auth"]
        data["auth"] = make_record(first)
        try:
            _rekey_vault(old, first)
        except Exception as exc:
            # Keep the old password usable. The vault is not touched.
            data["auth"] = previous
            _say("Password nahi badla, UD sir.")
            _say("Saved API keys re-encrypt nahi ho payi.")
            _say("Reason: {0}".format(exc))
            _say("Fix: python -m wave api list    (check karo keys khul rahi hain)")
            return None

        _reset_failures(data)
        store.save(data)
        _say("Password changed, UD sir.")
        return first


def _rekey_vault(old_password, new_password):
    """Re-encrypt saved API keys with the new password."""
    from . import vault

    if not vault.exists():
        return
    vault.rekey(old_password, new_password)
    _say("Saved API keys bhi naye password se lock ho gayi.")

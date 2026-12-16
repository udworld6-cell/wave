"""The WAVE password for this run, in memory only.

The key vault needs it. Nothing writes it to disk.
"""

from . import vault as vault_module

_password = None


def set_password(value):
    global _password
    _password = value


def get_password():
    return _password


def clear():
    set_password(None)


def vault():
    """Open the encrypted vault with the session password."""
    if not _password:
        raise vault_module.VaultError(
            "Vault ke liye password chahiye, UD sir. WAVE dobara kholo."
        )
    return vault_module.Vault(_password)

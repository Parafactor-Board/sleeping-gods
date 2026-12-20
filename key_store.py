"""The current Windows user's local Credential Manager entry for this plugin."""

try:
    import pywintypes
    import win32cred
except ImportError:
    win32cred = None


TARGET = "ParaFactor Board/sleeping-gods/OpenAI"


def load(target=TARGET):
    if win32cred is None:
        raise OSError("Credential Manager unavailable")
    try:
        blob = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
        return blob if isinstance(blob, str) else blob.decode("utf-16-le")
    except pywintypes.error as exc:
        if exc.winerror == 1168:  # ERROR_NOT_FOUND
            return ""
        raise OSError("Credential read failed") from None
    except UnicodeError:
        raise OSError("Invalid credential data") from None


def save(key, target=TARGET):
    if win32cred is None:
        raise OSError("Credential Manager unavailable")
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("Invalid API key")
    try:
        win32cred.CredWrite({
            "Type": win32cred.CRED_TYPE_GENERIC,
            "TargetName": target,
            "UserName": "OpenAI" if target == TARGET else "TTS",
            "CredentialBlob": key,
            "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
        })
    except pywintypes.error:
        raise OSError("Credential write failed") from None


def forget(target=TARGET):
    if win32cred is None:
        raise OSError("Credential Manager unavailable")
    try:
        win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC)
    except pywintypes.error as exc:
        if exc.winerror != 1168:
            raise OSError("Credential deletion failed") from None

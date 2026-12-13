"""Prompt-free Keychain attribute reads through ``SecItemCopyMatching``.

Why this module exists
----------------------
``keychain_claims`` needs the *attribute* channel of a Keychain item (service,
account, comment) for every replay check. Attribute access is **not** gated by
the item ACL, so it never raises the "wants to use your confidential
information" dialog and it also succeeds while the keychain is locked.

The ``security`` CLI can read attributes, but each read is a process spawn
(~15-25 ms) and a release performs several reads per operation. This module
performs the same attribute-only query in-process with
``SecItemCopyMatching`` and ``kSecReturnAttributes``:

* ``kSecReturnData`` is **never** set, so the protected password bytes are not
  requested and cannot be returned;
* there is no code path here that can read secret data;
* the caller (`keychain_claims`) falls back to the ``security`` CLI attribute
  read if this module is unavailable or returns an unexpected result, so a
  failure here never weakens the replay decision.

Safety notes
------------
``ctypes`` bindings are declared with explicit ``argtypes``/``restype``. The
query dictionary only ever contains ``kSecClass``, ``kSecAttrService``,
``kSecAttrAccount``, ``kSecReturnAttributes``, ``kSecMatchLimit`` and, for an
isolated keychain, ``kSecUseKeychain``. Every CoreFoundation object created
here is released; the constant ``CFStringRef`` globals are immortal and are
never released.

A process-wide probe runs on first use against a service/account that cannot
exist. If the probe does not produce a clean ``errSecItemNotFound``, the fast
path disables itself for the rest of the process and the CLI fallback is used.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import platform
import threading
from typing import Any

ERR_SEC_SUCCESS = 0
ERR_SEC_ITEM_NOT_FOUND = -25300
CF_STRING_ENCODING_UTF8 = 0x08000100

_STATE_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"status": "uninitialised", "detail": "", "reason": ""}

_CF_SECURITY_SYMBOLS = (
    "kSecClass",
    "kSecClassGenericPassword",
    "kSecAttrService",
    "kSecAttrAccount",
    "kSecAttrComment",
    "kSecReturnAttributes",
    "kSecMatchLimit",
    "kSecMatchLimitOne",
    "kSecMatchSearchList",
)


def _symbol_value(library: ctypes.CDLL, name: str) -> int:
    return int(ctypes.c_void_p.in_dll(library, name).value or 0)


class _Bindings:
    """Holds the lazily-bound CoreFoundation/Security symbols."""

    def __init__(self) -> None:
        self.cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation") or "CoreFoundation")
        self.sec = ctypes.CDLL(ctypes.util.find_library("Security") or "Security")

        self.cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self.cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        self.cf.CFDictionaryCreate.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
        ]
        self.cf.CFDictionaryCreate.restype = ctypes.c_void_p
        self.cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        self.cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        self.cf.CFStringGetCString.restype = ctypes.c_bool
        self.cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
        self.cf.CFGetTypeID.restype = ctypes.c_ulong
        self.cf.CFStringGetTypeID.argtypes = []
        self.cf.CFStringGetTypeID.restype = ctypes.c_ulong
        self.cf.CFRelease.argtypes = [ctypes.c_void_p]
        self.cf.CFRelease.restype = None
        self.cf.CFArrayCreate.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_long, ctypes.c_void_p,
        ]
        self.cf.CFArrayCreate.restype = ctypes.c_void_p

        self.sec.SecItemCopyMatching.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        self.sec.SecItemCopyMatching.restype = ctypes.c_int32
        self.sec.SecKeychainOpen.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
        self.sec.SecKeychainOpen.restype = ctypes.c_int32
        self.sec.SecKeychainCopyDefault.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        self.sec.SecKeychainCopyDefault.restype = ctypes.c_int32
        self.sec.CFRelease.argtypes = [ctypes.c_void_p]
        self.sec.CFRelease.restype = None

        self.keys = {name: _symbol_value(self.sec, name) for name in _CF_SECURITY_SYMBOLS}
        # Optional symbol: pin the legacy (login) keychain domain so
        # SecItemCopyMatching cannot silently resolve to the data-protection
        # keychain, which is a different store than the one
        # ``security add-generic-password`` writes to.
        try:
            self.data_protection_key = _symbol_value(self.sec, "kSecUseDataProtectionKeychain")
        except ValueError:
            self.data_protection_key = 0
        # kCFBooleanTrue/False are exported by CoreFoundation, not Security.
        self.true_ref = _symbol_value(self.cf, "kCFBooleanTrue")
        try:
            self.false_ref = _symbol_value(self.cf, "kCFBooleanFalse")
        except ValueError:
            self.false_ref = 0
        self.key_callbacks = ctypes.addressof(
            (ctypes.c_char * 1).in_dll(self.cf, "kCFTypeDictionaryKeyCallBacks")
        )
        self.value_callbacks = ctypes.addressof(
            (ctypes.c_char * 1).in_dll(self.cf, "kCFTypeDictionaryValueCallBacks")
        )
        self.array_callbacks = ctypes.addressof(
            (ctypes.c_char * 1).in_dll(self.cf, "kCFTypeArrayCallBacks")
        )

    # -- lifetime ---------------------------------------------------------
    def cfstring(self, value: str) -> int:
        pointer = self.cf.CFStringCreateWithCString(None, value.encode("utf-8"), CF_STRING_ENCODING_UTF8)
        if not pointer:
            raise OSError("CFStringCreateWithCString failed")
        return int(pointer)

    def release(self, pointer: int) -> None:
        if pointer:
            self.cf.CFRelease(ctypes.c_void_p(pointer))

    def read_string(self, dictionary: int, key: int) -> str | None:
        if not key:
            return None
        value = self.cf.CFDictionaryGetValue(ctypes.c_void_p(dictionary), ctypes.c_void_p(key))
        if not value:
            return None
        if self.cf.CFGetTypeID(ctypes.c_void_p(value)) != self.cf.CFStringGetTypeID():
            return None
        buffer = ctypes.create_string_buffer(4096)
        if not self.cf.CFStringGetCString(ctypes.c_void_p(value), buffer, 4096, CF_STRING_ENCODING_UTF8):
            return None
        return buffer.value.decode("utf-8", "replace")

    # -- query ------------------------------------------------------------
    def attributes(self, *, service: str, account: str, keychain_path: str | None) -> tuple[str, dict[str, str]]:
        """Return ``("found", attrs)``, ``("missing", {})`` or raise ``OSError``."""
        created: list[int] = []
        keychain = 0
        array_pointer = 0
        try:
            service_ref = self.cfstring(service)
            created.append(service_ref)
            account_ref = self.cfstring(account)
            created.append(account_ref)

            keys: list[int] = [
                self.keys["kSecClass"],
                self.keys["kSecAttrService"],
                self.keys["kSecAttrAccount"],
                self.keys["kSecReturnAttributes"],
                self.keys["kSecMatchLimit"],
            ]
            values: list[int] = [
                self.keys["kSecClassGenericPassword"],
                service_ref,
                account_ref,
                self.true_ref,
                self.keys["kSecMatchLimitOne"],
            ]
            if keychain_path:
                reference = ctypes.c_void_p()
                status = self.sec.SecKeychainOpen(keychain_path.encode("utf-8"), ctypes.byref(reference))
                if status != 0 or not reference:
                    raise OSError(f"SecKeychainOpen failed: {status}")
                keychain = int(reference.value or 0)
                # ``kSecUseKeychain`` is ignored by modern macOS for a keychain
                # outside the search list; ``kSecMatchSearchList`` is the
                # supported selector and never touches any other keychain.
                members = (ctypes.c_void_p * 1)(keychain)
                search_list = self.cf.CFArrayCreate(
                    None,
                    ctypes.cast(members, ctypes.POINTER(ctypes.c_void_p)),
                    1,
                    self.array_callbacks,
                )
                if not search_list:
                    raise OSError("CFArrayCreate failed")
                keys.append(self.keys["kSecMatchSearchList"])
                values.append(int(search_list))
                array_pointer = int(search_list)
            else:
                array_pointer = 0
                if self.data_protection_key and self.false_ref:
                    # Search only the legacy login keychain, matching the store
                    # the ``security`` CLI and this module's writes use.
                    keys.append(self.data_protection_key)
                    values.append(self.false_ref)

            key_array = (ctypes.c_void_p * len(keys))(*keys)
            value_array = (ctypes.c_void_p * len(values))(*values)
            dictionary = self.cf.CFDictionaryCreate(
                None,
                ctypes.cast(key_array, ctypes.POINTER(ctypes.c_void_p)),
                ctypes.cast(value_array, ctypes.POINTER(ctypes.c_void_p)),
                len(keys),
                self.key_callbacks,
                self.value_callbacks,
            )
            if not dictionary:
                raise OSError("CFDictionaryCreate failed")
            created.append(int(dictionary))
            result = ctypes.c_void_p()
            status = self.sec.SecItemCopyMatching(ctypes.c_void_p(dictionary), ctypes.byref(result))
            if status == ERR_SEC_ITEM_NOT_FOUND:
                return "missing", {}
            if status != ERR_SEC_SUCCESS or not result:
                raise OSError(f"SecItemCopyMatching failed: {status}")
            created.append(int(result.value or 0))
            attributes = {
                "account": self.read_string(int(result.value), self.keys["kSecAttrAccount"]) or account,
                "service": self.read_string(int(result.value), self.keys["kSecAttrService"]) or service,
                "comment": self.read_string(int(result.value), self.keys["kSecAttrComment"]) or "",
            }
            return "found", attributes
        finally:
            for pointer in reversed(created):
                self.release(pointer)
            if array_pointer:
                self.release(array_pointer)
            if keychain:
                self.sec.CFRelease(ctypes.c_void_p(keychain))


_BINDINGS: _Bindings | None = None
_BINDINGS_ERROR = ""


def _bindings() -> _Bindings | None:
    global _BINDINGS, _BINDINGS_ERROR
    if _BINDINGS is not None:
        return _BINDINGS
    if _BINDINGS_ERROR:
        return None
    try:
        _BINDINGS = _Bindings()
    except (OSError, AttributeError, ValueError) as exc:  # pragma: no cover - platform dependent
        _BINDINGS_ERROR = f"{type(exc).__name__}: {exc}"
        return None
    return _BINDINGS


def _probe(bindings: _Bindings) -> tuple[bool, str]:
    """Prove the attribute query works without touching a real item."""
    try:
        outcome, _ = bindings.attributes(
            service="com.teacher-ai-workstation.ns3gold21.probe",
            account="__probe__",
            keychain_path=None,
        )
    except OSError as exc:
        return False, str(exc)
    if outcome != "missing":
        return False, f"probe returned {outcome!r} for a service that cannot exist"
    return True, "attribute channel probe ok"


def status() -> dict[str, Any]:
    with _STATE_LOCK:
        return dict(_STATE)


def peek() -> dict[str, Any]:
    """Current channel state **without** probing the Keychain.

    Status and preflight reporting use this so a read-only command never issues
    even the harmless not-found probe against the login Keychain.
    """
    with _STATE_LOCK:
        return dict(_STATE)


def available() -> bool:
    """True when the in-process attribute channel is usable in this process."""
    with _STATE_LOCK:
        if _STATE["status"] in ("ready", "unavailable"):
            return _STATE["status"] == "ready"
        _STATE["status"] = "initialising"
    if platform.system() != "Darwin":
        result, detail = False, "not macOS"
    else:
        bindings = _bindings()
        if bindings is None:
            result, detail = False, f"ctypes bindings unavailable: {_BINDINGS_ERROR}"
        else:
            result, detail = _probe(bindings)
    with _STATE_LOCK:
        _STATE["status"] = "ready" if result else "unavailable"
        _STATE["detail"] = detail
        _STATE["reason"] = _BINDINGS_ERROR
    return result


def read_attributes(
    *, service: str, account: str, keychain_path: str | None = None,
) -> dict[str, str] | None:
    """Return item attributes, or ``None`` when the item does not exist.

    Raises ``OSError`` when the fast path is unavailable or the query fails; the
    caller then uses the ``security`` CLI attribute read. This function never
    requests ``kSecReturnData`` and therefore cannot read protected secret bytes.
    """
    if not available():
        raise OSError(f"attribute fast path unavailable: {status().get('detail')}")
    bindings = _bindings()
    if bindings is None:  # pragma: no cover - defensive
        raise OSError("ctypes bindings unavailable")
    outcome, attributes = bindings.attributes(
        service=service, account=account, keychain_path=keychain_path,
    )
    return attributes if outcome == "found" else None

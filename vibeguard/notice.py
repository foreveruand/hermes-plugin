"""Notice injected into model context when masking is active."""


def build_placeholder_notice(prefix: str = "__VG_", has_entities: bool = True) -> str:
    parts = [
        "[VibeGuard] Sensitive values in this conversation were masked locally before reaching you."
    ]
    if has_entities:
        parts.append(
            "Site and device names appear as stable codes such as __VG_HIDDEN_S12__ and __VG_HIDDEN_K3__;"
        )
    parts.append(
        "every other masked value appears as an opaque placeholder such as "
        f"{prefix}SECRET_0123456789ab__."
    )
    parts.append(
        "These are intentional references, NOT file corruption, encoding errors, or mistakes: do not "
        "decode, reconstruct, or ask the user to confirm them. If you must repeat one (for example "
        "inside a shell command, path, or code edit), reproduce it verbatim; local tooling resolves it "
        "to the real value before execution. Never invent the value behind a code or placeholder."
    )
    return " ".join(parts)

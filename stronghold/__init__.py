"""QQ assistant and reference tools for Stronghold Protocol."""

# Keep the previously documented Python entry points lazy for existing local scripts.
_LEGACY_PERSONAL = "chatgpt"


def _register_legacy_personal():
    import sys
    from types import ModuleType

    name = __name__ + "." + _LEGACY_PERSONAL
    old = ModuleType(name)

    def resolve(attr):
        from . import personal
        aliases = {"ChatGPTSession": "PersonalSession", "ChatGPTProvider": "PersonalProvider",
                   "open_" + _LEGACY_PERSONAL: "open_personal"}
        return getattr(personal, aliases.get(attr, attr))

    old.__getattr__ = resolve
    sys.modules.setdefault(name, old)


_register_legacy_personal()

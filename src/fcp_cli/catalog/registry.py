"""Unified CatalogRegistry resolving aliases, friendly names, raw UIDs, bundles, and SFX."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import unicodedata

from fcp_cli import profiles
from fcp_cli.core.errors import NotFoundError, suggest
from fcp_cli.catalog.builtins import (
    AUDIO_BUNDLE_ALIASES,
    AUDIO_UNIT_ALIASES,
    GENERATOR_ALIASES,
    SFX_SEMANTIC_KEYWORDS,
    TITLE_ALIASES,
    TRANSITION_ALIASES,
    VIDEO_FX_ALIASES,
)
from fcp_cli.catalog.fcp_scanner import (
    BUILTIN_MOTION_ROOTS,
    USER_MOTION_ROOT,
    AudioBundleSpec,
    CatalogEntry,
    AUDIO_EXTS,
    get_sfx_dirs,
    inspect_motion_template,
    scan_audio_effects_and_bundles,
    scan_fxplugs,
    scan_motion_templates,
    scan_sfx,
)


def _norm(s: str) -> str:
    return s.strip().lower().replace("_", "-").replace(" ", "-")


def _fold(s: str) -> str:
    # macOS may store accents and kana decomposed; compare in one form.
    return unicodedata.normalize("NFC", s).strip().lower()


class CatalogRegistry:
    """Lazy-cached registry over all built-in and user FCP resources."""

    def __init__(self) -> None:
        self._loaded = False
        self._sfx_dirs: list[Path] | None = None
        self._entries: list[CatalogEntry] = []
        self._bundles: dict[str, AudioBundleSpec] = {}
        self._sfx_entries: list[CatalogEntry] = []

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        entries: list[CatalogEntry] = []
        for root in BUILTIN_MOTION_ROOTS:
            entries.extend(scan_motion_templates(root, "...", "builtin-motion"))
        entries.extend(scan_motion_templates(USER_MOTION_ROOT, "~", "user-motion"))
        entries.extend(scan_fxplugs())
        audio_entries, bundles = scan_audio_effects_and_bundles()
        entries.extend(audio_entries)
        self._entries = entries
        self._bundles = bundles
        self._loaded = True

    def _ensure_sfx(self) -> None:
        # Your own sound folders come before Apple's, so your sounds win ties.
        own = [d for d in profiles.active().asset_dirs("sfx_dirs") if d.is_dir()]
        dirs = own + [d for d in get_sfx_dirs() if d not in own]
        if dirs != self._sfx_dirs:
            self._sfx_entries = scan_sfx(dirs)
            self._sfx_dirs = dirs

    def list_items(self, kind: str | None = None, query: str | None = None) -> list[CatalogEntry]:
        if kind == "sfx":
            self._ensure_sfx()
            pool = self._sfx_entries
        elif kind is None:
            self._ensure_loaded()
            pool = self._entries
        else:
            self._ensure_loaded()
            pool = [e for e in self._entries if e.kind == kind]

        if query:
            q = query.strip().lower()
            tokens = [t for t in q.replace("-", " ").split() if t]
            pool = [
                e
                for e in pool
                if all(t in f"{e.name} {e.category} {e.uid}".lower() for t in tokens)
            ]
        return sorted(pool, key=lambda e: (e.kind, e.source, e.name.lower()))

    def _alias_map(self, kind: str) -> dict[str, tuple[str, str]]:
        return {
            "video": VIDEO_FX_ALIASES,
            "transition": TRANSITION_ALIASES,
            "title": TITLE_ALIASES,
            "generator": GENERATOR_ALIASES,
            "audio": AUDIO_UNIT_ALIASES,
        }.get(kind, {})

    def resolve(self, kind: str, query: str, _seen: tuple[str, ...] = ()) -> CatalogEntry:
        """Resolve a profile alias, built-in alias, raw UID, friendly name, or substring."""
        q_raw = query.strip()
        for cand in profiles.active().template_candidates(kind, q_raw):
            # Third-party templates may not be installed here, so try each in turn.
            try:
                if cand == q_raw or cand in _seen:
                    return self._resolve_direct(kind, cand)
                return self.resolve(kind, cand, (*_seen, q_raw))
            except NotFoundError:
                continue
        return self._resolve_direct(kind, q_raw)

    def _resolve_direct(self, kind: str, q_raw: str) -> CatalogEntry:
        # Allow direct raw UIDs
        if q_raw.startswith((".../", "~/", "FxPlug:", "AudioUnit:")):
            name = Path(q_raw).stem if q_raw.endswith((".moef", ".moti", ".motr", ".motn")) else q_raw
            return CatalogEntry(kind=kind, name=name, uid=q_raw, source="raw-uid")

        q_norm = _norm(q_raw)
        amap = self._alias_map(kind)
        if q_norm in amap:
            name, uid = amap[q_norm]
            src = "builtin-fxplug" if uid.startswith("FxPlug:") else "builtin-au" if uid.startswith("AudioUnit:") else "builtin-motion"
            return CatalogEntry(kind=kind, name=name, uid=uid, source=src)

        self._ensure_loaded()
        candidates = [e for e in self._entries if e.kind == kind]

        # Exact normalized name match (prefer builtin over user if tie)
        exact = [e for e in candidates if _norm(e.name) == q_norm]
        if exact:
            return sorted(exact, key=lambda e: 0 if e.source.startswith("builtin") else 1)[0]

        # Substring match
        q_low = q_raw.lower()
        partial = [e for e in candidates if q_low in e.name.lower() or q_low in e.uid.lower()]
        if partial:
            return sorted(partial, key=lambda e: (len(e.name), 0 if e.source.startswith("builtin") else 1))[0]

        near = suggest(q_raw, [*amap, *(e.name for e in candidates)])
        raise NotFoundError(
            f"Could not find {kind} matching {q_raw!r}",
            code=f"unknown_{kind}",
            hint=(f"Did you mean {', '.join(near)}? " if near else "")
            + f"Search with: fcp-cli catalog list --type {kind} --query <word>",
        )

    def resolve_audio_bundle(self, query: str) -> AudioBundleSpec | None:
        self._ensure_loaded()
        q_norm = _norm(query)
        target_name = AUDIO_BUNDLE_ALIASES.get(q_norm)
        if target_name and target_name.lower() in self._bundles:
            return self._bundles[target_name.lower()]
        q_low = query.strip().lower()
        if q_low in self._bundles:
            return self._bundles[q_low]
        for key, spec in self._bundles.items():
            if _norm(key) == q_norm:
                return spec
        return None

    def search_sfx(self, query: str, limit: int = 20) -> list[CatalogEntry]:
        self._ensure_sfx()
        q_low = _fold(query)
        q_norm = _norm(query)
        keywords = list(SFX_SEMANTIC_KEYWORDS.get(q_norm, (q_low,)))
        if q_low not in keywords:
            keywords.insert(0, q_low)

        scored: list[tuple[int, CatalogEntry]] = []
        for entry in self._sfx_entries:
            ename = _fold(entry.name)
            hay = f"{ename} {_fold(entry.category)}"
            score = 0
            if q_low == ename:
                score += 200
            if q_low in ename:
                score += 100
            for idx, kw in enumerate(keywords):
                if kw in hay:
                    score += max(10, 60 - idx * 8)
            if score > 0:
                # Prefer shorter/cleaner matches for generic queries like "whoosh"
                scored.append((score - min(len(entry.name), 40) // 10, entry))

        scored.sort(key=lambda pair: (-pair[0], pair[1].name.lower()))
        return [e for _, e in scored[:limit]]

    def resolve_sfx(self, query_or_path: str) -> Path:
        return self.resolve_sfx_cue(query_or_path)[0]

    def resolve_sfx_cue(self, query_or_path: str) -> tuple[Path, float | None]:
        """Return ``(sound file, cue volume in dB or None)``.

        A profile cue such as ``pop`` lists the exact files to prefer; when none of
        them exists here, the cue's search words pick the closest installed sound.
        """
        p = Path(query_or_path).expanduser()
        if p.is_file():
            return p.resolve(), None
        if "/" in query_or_path or p.suffix.lower() in AUDIO_EXTS:
            raise NotFoundError(f"Sound file not found: {query_or_path}", code="file_not_found", hint="Check the path, or use a cue such as pop or whoosh")
        self._ensure_sfx()
        cue = profiles.active().section("sfx").get(query_or_path.strip().lower())
        if cue:
            by_name = {_fold(e.name): e for e in reversed(self._sfx_entries)}
            for want in cue.get("files", []):
                hit = by_name.get(_fold(want))
                if hit is not None:
                    return Path(hit.uid).resolve(), cue.get("volume_db")
        searches = [cue["search"]] if cue and cue.get("search") else []
        for q in [*searches, query_or_path]:
            matches = self.search_sfx(q, limit=1)
            if matches:
                return Path(matches[0].uid).resolve(), cue.get("volume_db") if cue else None
        cues = sorted(profiles.active().section("sfx"))
        raise NotFoundError(
            f"No sound found matching {query_or_path!r}",
            code="unknown_sfx",
            hint=f"Cues in this profile: {', '.join(cues)}. Or search with: fcp-cli sfx search <word>, or pass a file path.",
        )

    def inspect(self, kind: str, query: str) -> dict[str, Any]:
        if kind == "audio-bundle":
            spec = self.resolve_audio_bundle(query)
            if spec is None:
                raise ValueError(f"Audio bundle not found: {query!r}")
            return {
                "name": spec.name,
                "category": spec.category,
                "path": spec.path,
                "effects": [
                    {"name": e.name, "uid": e.uid, "params": e.params}
                    for e in spec.effects
                ],
            }
        entry = self.resolve(kind, query)
        result = entry.to_dict()
        # If backed by a Motion XML file, include published parameters
        if entry.path and entry.path.endswith((".moti", ".moef", ".motr", ".motn")):
            try:
                result["template"] = inspect_motion_template(entry.path)
            except Exception:
                pass
        elif entry.uid.startswith(".../"):
            rel = entry.uid[4:]
            for root in BUILTIN_MOTION_ROOTS:
                cand = root / rel
                if cand.is_file():
                    try:
                        result["template"] = inspect_motion_template(cand)
                    except Exception:
                        pass
                    break
        elif entry.uid.startswith("~/"):
            cand = USER_MOTION_ROOT / entry.uid[2:]
            if cand.is_file():
                try:
                    result["template"] = inspect_motion_template(cand)
                except Exception:
                    pass
        return result


_DEFAULT_REGISTRY: CatalogRegistry | None = None


def get_registry() -> CatalogRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = CatalogRegistry()
    return _DEFAULT_REGISTRY

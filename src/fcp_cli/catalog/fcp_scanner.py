"""Dynamic scanner for installed Final Cut Pro templates, FxPlugs, AudioUnits, effectBundles, and SFX."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import plistlib
from typing import Any
import xml.etree.ElementTree as ET

BUILTIN_MOTION_ROOTS = (
    Path("/Applications/Final Cut Pro.app/Contents/PlugIns/MediaProviders/MotionEffect.fxp/Contents/Resources/PETemplates.localized"),
    Path("/Applications/Final Cut Pro.app/Contents/PlugIns/MediaProviders/MotionEffect.fxp/Contents/Resources/Templates.localized"),
)
USER_MOTION_ROOT = Path.home() / "Movies" / "Motion Templates.localized"
FXPLUG_INFO_PLIST = Path(
    "/Applications/Final Cut Pro.app/Contents/PlugIns/InternalFiltersXPC.pluginkit/"
    "Contents/PlugIns/Filters.bundle/Contents/Info.plist"
)
EFFECT_BUNDLES_DIR = Path(
    "/Applications/Final Cut Pro.app/Contents/Frameworks/Flexo.framework/"
    "Versions/A/Resources/Effect Bundles"
)
APPLE_SFX_DIR = Path("/Library/Audio/Apple Loops/Apple/Final Cut Pro Sound Effects")
CONFIG_PATH = Path.home() / ".config" / "fcp-cli" / "config.json"

AUDIO_EXTS = {".caf", ".wav", ".mp3", ".m4a", ".aif", ".aiff", ".aac", ".flac", ".ogg"}

_EXT_TO_TYPE = {
    ".moef": "video",
    ".motr": "transition",
    ".moti": "title",
    ".motn": "generator",
}


@dataclass
class CatalogEntry:
    kind: str  # "video" | "transition" | "title" | "generator" | "audio" | "audio-bundle" | "sfx"
    name: str
    uid: str
    source: str  # "builtin-motion" | "builtin-fxplug" | "user-motion" | "builtin-au" | "builtin-bundle" | "sfx"
    category: str = ""
    path: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "kind": self.kind,
            "name": self.name,
            "uid": self.uid,
            "source": self.source,
            "category": self.category,
        }
        if self.path:
            d["path"] = self.path
        if self.extra:
            d["extra"] = self.extra
        return d


@dataclass
class AudioBundleEffect:
    name: str
    uid: str
    params: list[dict[str, str]]


@dataclass
class AudioBundleSpec:
    name: str
    category: str
    path: str
    effects: list[AudioBundleEffect]


def _clean_localized(part: str) -> str:
    return part[:-10] if part.endswith(".localized") else part


def scan_motion_templates(root: Path, uid_prefix: str, source_label: str) -> list[CatalogEntry]:
    if not root.is_dir():
        return []
    entries: list[CatalogEntry] = []
    for ext, kind in _EXT_TO_TYPE.items():
        for file_path in root.rglob(f"*{ext}"):
            rel = file_path.relative_to(root)
            parts = rel.parts
            if len(parts) < 2:
                continue
            uid = f"{uid_prefix}/{'/'.join(parts)}"
            name = file_path.stem
            # Category is middle folders between top-level Effects.localized and template folder
            cat_parts = [_clean_localized(p) for p in parts[1:-2]]
            category = " / ".join(cat_parts)
            entries.append(
                CatalogEntry(
                    kind=kind,
                    name=name,
                    uid=uid,
                    source=source_label,
                    category=category,
                    path=str(file_path),
                )
            )
    return entries


def scan_fxplugs() -> list[CatalogEntry]:
    if not FXPLUG_INFO_PLIST.is_file():
        return []
    try:
        with FXPLUG_INFO_PLIST.open("rb") as f:
            data = plistlib.load(f)
    except Exception:
        return []
    entries: list[CatalogEntry] = []
    for plug in data.get("ProPlugPlugInList", []):
        uuid = plug.get("uuid")
        display_raw = plug.get("displayName", "")
        cls_name = plug.get("className", "")
        if not uuid or "OSC" in display_raw or "OSC" in cls_name:
            continue
        is_transition = "Transition Name" in display_raw
        kind = "transition" if is_transition else "video"
        clean_name = display_raw.split("::", 1)[0].strip()
        # Insert spaces into CamelCase names for friendlier display
        pretty = ""
        for idx, ch in enumerate(clean_name):
            if idx > 0 and ch.isupper() and clean_name[idx - 1].islower():
                pretty += " "
            pretty += ch
        entries.append(
            CatalogEntry(
                kind=kind,
                name=pretty,
                uid=f"FxPlug:{uuid}",
                source="builtin-fxplug",
                category="FxPlug",
                extra={"className": cls_name},
            )
        )
    return entries


def parse_effect_bundle(path: Path) -> AudioBundleSpec | None:
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception:
        return None

    stem = path.name
    for suffix in (".audio.effectBundle", ".effectBundle"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    parts = stem.split(".")
    bname = parts[0]
    category = parts[1] if len(parts) > 1 else "Audio"

    # Use first EffectBundlePart as canonical preset chain
    part = root.find(".//EffectBundlePart")
    container = part if part is not None else root
    effects: list[AudioBundleEffect] = []
    for eff in container.findall(".//Effect"):
        ename = eff.attrib.get("name", "")
        eid_el = eff.find("effectID")
        if eid_el is None or not eid_el.text:
            continue
        euid = eid_el.text.strip()
        params: list[dict[str, str]] = []
        for pr in eff.findall(".//parameter"):
            pid = pr.attrib.get("id")
            pname = pr.attrib.get("name", pid or "")
            pval = (pr.text or "").strip()
            if pid and pval != "":
                params.append({"key": pid, "name": pname, "value": pval})
        effects.append(AudioBundleEffect(name=ename, uid=euid, params=params))
    return AudioBundleSpec(name=bname, category=category, path=str(path), effects=effects)


def scan_audio_effects_and_bundles() -> tuple[list[CatalogEntry], dict[str, AudioBundleSpec]]:
    if not EFFECT_BUNDLES_DIR.is_dir():
        return [], {}
    entries: list[CatalogEntry] = []
    bundles: dict[str, AudioBundleSpec] = {}
    au_seen: dict[str, str] = {}

    for bpath in sorted(EFFECT_BUNDLES_DIR.glob("*.effectBundle")):
        spec = parse_effect_bundle(bpath)
        if spec is None or not spec.effects:
            continue
        bundles[spec.name.lower()] = spec
        entries.append(
            CatalogEntry(
                kind="audio-bundle",
                name=spec.name,
                uid=f"bundle:{spec.name}",
                source="builtin-bundle",
                category=spec.category,
                path=spec.path,
                extra={"effects": [e.name for e in spec.effects]},
            )
        )
        for eff in spec.effects:
            au_seen.setdefault(eff.uid, eff.name)
        # Also discover AudioUnits declared in secondary EffectBundleParts
        try:
            broot = ET.parse(bpath).getroot()
            for eff in broot.findall(".//Effect"):
                eid_el = eff.find("effectID")
                if eid_el is not None and eid_el.text:
                    au_seen.setdefault(eid_el.text.strip(), eff.attrib.get("name", ""))
        except Exception:
            pass

    for uid, ename in sorted(au_seen.items(), key=lambda item: item[1]):
        entries.append(
            CatalogEntry(
                kind="audio",
                name=ename,
                uid=uid,
                source="builtin-au",
                category="AudioUnit",
            )
        )
    return entries, bundles


def get_sfx_dirs() -> list[Path]:
    dirs: list[Path] = []
    if APPLE_SFX_DIR.is_dir():
        dirs.append(APPLE_SFX_DIR)
    env_dirs = os.environ.get("FCP_CLI_SFX_DIRS", "")
    for item in env_dirs.split(os.pathsep):
        if item.strip():
            p = Path(item.strip()).expanduser()
            if p.is_dir():
                dirs.append(p)
    if CONFIG_PATH.is_file():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for item in cfg.get("sfx_dirs", []):
                p = Path(item).expanduser()
                if p.is_dir():
                    dirs.append(p)
        except Exception:
            pass
    # Deduplicate preserving order
    seen: set[Path] = set()
    unique: list[Path] = []
    for d in dirs:
        rp = d.resolve()
        if rp not in seen:
            seen.add(rp)
            unique.append(d)
    return unique


def scan_sfx(dirs: list[Path] | None = None) -> list[CatalogEntry]:
    entries: list[CatalogEntry] = []
    for root in get_sfx_dirs() if dirs is None else dirs:
        for file_path in root.rglob("*"):
            if not file_path.is_file() or file_path.suffix.lower() not in AUDIO_EXTS:
                continue
            rel = file_path.relative_to(root)
            category = " / ".join(rel.parts[:-1]) if len(rel.parts) > 1 else root.name
            entries.append(
                CatalogEntry(
                    kind="sfx",
                    name=file_path.stem,
                    uid=str(file_path),
                    source="sfx",
                    category=category,
                    path=str(file_path),
                )
            )
    return entries


def inspect_motion_template(path: str | Path) -> dict[str, Any]:
    """Parse a Motion template XML file (.moti/.moef/.motr/.motn) to list published parameters."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"Motion template not found: {p}")
    tree = ET.parse(p)
    root = tree.getroot()
    params: list[dict[str, str]] = []
    for target in root.findall(".//publishSettings//target"):
        params.append(
            {
                "name": target.attrib.get("name", ""),
                "object": target.attrib.get("object", ""),
                "channel": target.attrib.get("channel", ""),
                "key": f"{target.attrib.get('object', '')}/{target.attrib.get('channel', '').lstrip('./')}",
            }
        )
    return {
        "name": p.stem,
        "path": str(p),
        "published_parameters": params,
    }

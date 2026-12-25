"""Final Cut Pro bridge: strictly read-only .fcpbundle inspection and safe FCPXML import."""

from __future__ import annotations

import copy
from pathlib import Path
import plistlib
import subprocess
import tempfile
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.dtd import normalize_tree, validate_dtd


def inspect_bundle(bundle_path: str | Path) -> dict[str, Any]:
    """Read-only inspection of a ``.fcpbundle`` library (reads folder names and plists only, never writes)."""
    bp = Path(bundle_path).expanduser().resolve()
    if not bp.exists():
        raise FileNotFoundError(f"FCP bundle not found: {bp}")

    info: dict[str, Any] = {
        "path": str(bp),
        "name": bp.name,
        "settings": {},
        "version": {},
        "events": [],
    }
    for key, fname in (("settings", "Settings.plist"), ("version", "CurrentVersion.plist")):
        pf = bp / fname
        if pf.is_file():
            try:
                with pf.open("rb") as f:
                    info[key] = plistlib.load(f)
            except Exception as exc:
                info[key] = {"error": str(exc)}

    for entry in sorted(bp.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.startswith((".", "__")) or entry.name in (
            "Motion Templates.localized",
            "VideoSegmentationFiles",
        ):
            continue
        ev_db = entry / "CurrentVersion.fcpevent"
        ev_data: dict[str, Any] = {
            "name": entry.name,
            "has_db": ev_db.is_file(),
            "projects": [],
        }
        if ev_db.is_file():
            # FCP stores each project as a folder inside its event folder.
            for sub in sorted(entry.iterdir()):
                if sub.name not in ("Original Media", "Render Files", "Transcoded Media", "Shared Items", "Analysis Files"):
                    if (sub / "CurrentVersion.fcpevent").is_file():
                        ev_data["projects"].append(sub.name)
        info["events"].append(ev_data)
    return info


def export_fcpxmld(xml_path: str | Path, out_bundle_path: str | Path) -> dict[str, Any]:
    """Package an ``.fcpxml`` file into a standard ``.fcpxmld`` bundle."""
    doc = FCPDocument.load(xml_path)
    out = Path(out_bundle_path).expanduser().resolve()
    if out.suffix != ".fcpxmld":
        out = out.with_suffix(".fcpxmld")
    res = doc.save(out, validate=True, save_history=False)
    return {
        "bundle_path": str(out),
        "info_fcpxml": str(out / "Info.fcpxml"),
        "valid": res.valid if res else True,
    }


def prepare_import_xml(
    xml_path: str | Path,
    library_path: str | Path | None = None,
    *,
    copy_assets: bool = False,
    suppress_warnings: bool = True,
    output_path: str | Path | None = None,
) -> Path:
    """Create a DTD-valid FCPXML copy containing ``<import-options>`` for Final Cut Pro import."""
    doc = FCPDocument.load(xml_path)
    root = copy.deepcopy(doc.root)

    old_opts = root.find("import-options")
    if old_opts is not None:
        root.remove(old_opts)

    lib_el = root.find("library")
    if lib_el is not None and "location" in lib_el.attrib:
        lib_el.attrib.pop("location", None)

    imp = ET.Element("import-options")
    ET.SubElement(imp, "option", {"key": "copy assets", "value": "1" if copy_assets else "0"})
    if library_path is not None:
        lib_p = Path(library_path).expanduser().resolve()
        lib_uri = lib_p.as_uri()
        if not lib_uri.endswith("/"):
            lib_uri += "/"
        ET.SubElement(imp, "option", {"key": "library location", "value": lib_uri})
    ET.SubElement(imp, "option", {"key": "suppress warnings", "value": "1" if suppress_warnings else "0"})

    root.insert(0, imp)
    normalize_tree(root)

    if output_path is not None:
        dest = Path(output_path).expanduser().resolve()
    else:
        tmp_dir = Path(tempfile.mkdtemp(prefix="fcp_cli_import_"))
        dest = tmp_dir / Path(xml_path).name
        if dest.suffix != ".fcpxml":
            dest = dest.with_suffix(".fcpxml")

    tmp_doc = FCPDocument(root, path=dest)
    val = tmp_doc.save(dest, validate=True, save_history=False)
    if val is not None and not val.valid:
        raise ValueError(f"Prepared import FCPXML failed validation: {val.dtd_output}")
    return dest


def import_to_fcp(
    xml_path: str | Path,
    *,
    library_path: str | Path | None = None,
    copy_assets: bool = False,
    suppress_warnings: bool = True,
    open_app: bool = True,
    as_fcpxmld: bool = False,
) -> dict[str, Any]:
    """Validate, attach ``<import-options>``, and open an FCPXML file in Final Cut Pro."""
    prepared = prepare_import_xml(
        xml_path,
        library_path=library_path,
        copy_assets=copy_assets,
        suppress_warnings=suppress_warnings,
    )
    target = prepared
    if as_fcpxmld:
        bundle_out = prepared.with_suffix(".fcpxmld")
        export_fcpxmld(prepared, bundle_out)
        target = bundle_out

    dtd_res = validate_dtd(target / "Info.fcpxml" if as_fcpxmld else target)
    opened = False
    open_stderr = ""
    if open_app:
        proc = subprocess.run(
            ["open", "-a", "Final Cut Pro", str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        opened = proc.returncode == 0
        open_stderr = (proc.stderr or "").strip()

    return {
        "source_xml": str(Path(xml_path).expanduser().resolve()),
        "import_target": str(target),
        "library_path": str(Path(library_path).expanduser().resolve()) if library_path else None,
        "copy_assets": copy_assets,
        "suppress_warnings": suppress_warnings,
        "dtd_valid": dtd_res.valid,
        "opened_in_fcp": opened,
        "stderr": open_stderr,
    }

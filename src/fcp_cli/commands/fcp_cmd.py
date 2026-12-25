"""Final Cut Pro libraries and import."""

from __future__ import annotations

import argparse

from fcp_cli.commands import Tree, emit
from fcp_cli.ops.fcp_bridge import export_fcpxmld, import_to_fcp, inspect_bundle


def register(tree: Tree) -> None:
    p = tree.add("fcp", "inspect-bundle", help="List the events and projects in a library, without changing it")
    p.add_argument("bundle", help=".fcpbundle path")
    p.set_defaults(func=_inspect)
    p = tree.add("fcp", "import", help="Check a project and open it in Final Cut Pro")
    p.add_argument("xml", help="project file")
    p.add_argument("--library", default=None, help="library to import into; Final Cut Pro asks when omitted")
    p.add_argument("--copy-assets", action="store_true", help="copy media into the library")
    p.add_argument("--show-warnings", action="store_true", help="let Final Cut Pro show its import warnings")
    p.add_argument("--no-open", action="store_true", help="prepare and check only")
    p.add_argument("--as-fcpxmld", action="store_true", help="send a .fcpxmld bundle")
    p.set_defaults(func=_import)
    p = tree.add("fcp", "export-bundle", help="Package a project as a .fcpxmld bundle")
    p.add_argument("xml", help="project file")
    p.add_argument("output", help="bundle path")
    p.set_defaults(func=_export)


def _inspect(args: argparse.Namespace) -> int:
    emit(inspect_bundle(args.bundle), as_json=args.json)
    return 0


def _import(args: argparse.Namespace) -> int:
    res = import_to_fcp(
        args.xml,
        library_path=args.library,
        copy_assets=args.copy_assets,
        suppress_warnings=not args.show_warnings,
        open_app=not (args.no_open or args.dry_run),
        as_fcpxmld=args.as_fcpxmld,
    )
    emit(res, as_json=args.json)
    return 0


def _export(args: argparse.Namespace) -> int:
    emit(export_fcpxmld(args.xml, args.output), as_json=args.json)
    return 0

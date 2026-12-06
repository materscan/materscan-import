"""Command line: python -m materscan_import.core.cli Rilievo.materscan out.ifc [--no-refine]"""
from __future__ import annotations

import argparse
import json

from . import reader, model as mdl, ifc_builder


def convert(path: str, out: str, *, refine: bool = True, thickness: float = 0.30,
            max_points: int = 2_000_000) -> dict:
    pkg = reader.open_package(path)
    if pkg.rooms is None:
        raise SystemExit("Il pacchetto non contiene rooms.json (nessun dato RoomPlan).")
    m = mdl.from_rooms_json(pkg.rooms, default_thickness=thickness)
    if refine:
        pts = reader.xyz(reader.read_points(pkg, max_points=max_points))
        mdl.refine_with_cloud(m, pts)
    mdl.finalize(m)
    f = ifc_builder.build_ifc(m, name=pkg.name, manifest=pkg.manifest)
    f.write(out)
    return report(pkg, m)


def report(pkg, m) -> dict:
    walls = [{"id": w.id[:8], **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in w.refine.items()}}
             for w in m.walls]
    return {"punti": pkg.point_count, "muri": len(m.walls),
            "aperture": sum(len(w.openings) for w in m.walls),
            "pavimenti": [{"quota": round(fl.elevation, 4), "soffitto": None if fl.ceiling is None else round(fl.ceiling, 4)}
                          for fl in m.floors],
            "oggetti": len(m.objects), "dettaglio_muri": walls, "note": pkg.notes + m.notes}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("package")
    ap.add_argument("out")
    ap.add_argument("--no-refine", action="store_true")
    ap.add_argument("--thickness", type=float, default=0.30)
    a = ap.parse_args()
    print(json.dumps(convert(a.package, a.out, refine=not a.no_refine, thickness=a.thickness),
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

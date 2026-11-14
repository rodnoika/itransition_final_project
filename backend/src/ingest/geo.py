"""Place air-quality stations in TLC taxi zones (point-in-polygon).

The TLC shapefile is in NY State Plane Long Island, US feet (EPSG:2263). Station points are
projected into it, so the polygons are used as published. A station outside every zone is
"Outside NYC" (New Jersey, Long Island, Westchester). The Fabric notebook nb_03_silver
contains a copy of this function.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Zone:
    location_id: int
    borough: str
    zone: str


class ZoneLocator:
    def __init__(self, shapefile_zip: Path):
        import shapefile  # pyshp
        from pyproj import Transformer
        from shapely.geometry import shape
        from shapely.strtree import STRtree

        with zipfile.ZipFile(shapefile_zip) as zf:
            names = zf.namelist()

            def member(ext: str):
                return zf.open(next(n for n in names if n.lower().endswith(ext)))

            reader = shapefile.Reader(shp=member(".shp"), shx=member(".shx"), dbf=member(".dbf"))
            fields = [f[0] for f in reader.fields[1:]]
            self._zones: list[Zone] = []
            geoms = []
            for sr in reader.iterShapeRecords():
                rec = dict(zip(fields, sr.record))
                self._zones.append(Zone(int(rec["LocationID"]), str(rec["borough"]), str(rec["zone"])))
                geoms.append(shape(sr.shape.__geo_interface__))
        self._tree = STRtree(geoms)
        self._geoms = geoms
        self._to_stateplane = Transformer.from_crs("EPSG:4326", "EPSG:2263", always_xy=True)

    def locate(self, lat: float | None, lon: float | None) -> Zone | None:
        if lat is None or lon is None:
            return None
        from shapely.geometry import Point

        x, y = self._to_stateplane.transform(lon, lat)
        pt = Point(x, y)
        for i in self._tree.query(pt):
            if self._geoms[i].contains(pt):
                return self._zones[i]
        return None

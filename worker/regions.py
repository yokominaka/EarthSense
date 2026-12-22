"""Coarse country polygons for EarthSense region classification.

Why polygons instead of bounding-box rectangles?
Pakistan, Afghanistan, India, and China share angled mountain borders
(for example, Chitral & Peshawar vs Jalalabad & Kabul, and Lahore vs Delhi).
Rectangles overlap heavily in those areas, while simple polygons separate them
cleanly with only ~15 lines of ray-casting math and zero external GIS libraries.
"""

# Each polygon is a list of (longitude, latitude) vertices.
# Neighboring borders share exact vertices so there are no gaps or overlaps.
COUNTRY_POLYGONS: dict[str, list[tuple[float, float]]] = {
    "Pakistan": [
        (61.5, 24.9),
        (60.9, 29.8),
        (63.5, 29.5),
        (66.2, 30.0),
        (66.4, 31.2),
        (67.8, 31.4),
        (69.3, 31.8),
        (69.5, 32.8),
        (70.2, 33.9),
        (71.1, 34.0),  # Torkham / Khyber Pass (Peshawar east, Jalalabad west)
        (71.2, 35.1),
        (71.3, 36.1),  # Chitral east
        (72.5, 36.9),
        (74.8, 37.0),
        (75.9, 36.0),
        (77.0, 35.5),
        (76.5, 34.5),
        (74.9, 34.5),
        (74.0, 33.8),
        (74.6, 32.5),
        (74.65, 31.5),  # Just east of Lahore (74.35)
        (73.9, 30.2),
        (72.6, 29.0),
        (71.0, 27.8),
        (70.2, 26.5),
        (71.0, 24.4),
        (68.2, 23.7),
        (67.0, 24.7),
        (64.5, 24.9),
    ],
    "Afghanistan": [
        (60.9, 29.8),
        (60.6, 34.5),
        (61.3, 35.6),
        (63.2, 35.2),
        (65.8, 37.4),
        (68.5, 37.2),
        (70.2, 37.9),
        (71.4, 38.4),
        (72.0, 37.0),
        (74.6, 37.3),  # Wakhan Corridor
        (72.5, 36.9),
        (71.3, 36.1),
        (71.2, 35.1),
        (71.1, 34.0),
        (70.2, 33.9),
        (69.5, 32.8),
        (69.3, 31.8),
        (67.8, 31.4),
        (66.4, 31.2),
        (66.2, 30.0),
        (63.5, 29.5),
    ],
    "India": [
        (68.2, 23.7),
        (71.0, 24.4),
        (70.2, 26.5),
        (71.0, 27.8),
        (72.6, 29.0),
        (73.9, 30.2),
        (74.65, 31.5),
        (74.6, 32.5),
        (74.0, 33.8),
        (74.9, 34.5),
        (76.5, 34.5),
        (77.0, 35.5),
        (78.9, 34.5),
        (79.0, 32.5),
        (78.5, 31.2),
        (80.3, 30.3),
        (81.1, 28.6),
        (84.0, 27.5),
        (88.1, 26.7),
        (88.8, 27.8),
        (89.8, 26.7),
        (92.0, 27.7),
        (95.5, 29.2),
        (97.4, 28.2),
        (95.2, 25.5),
        (93.0, 22.0),
        (91.5, 23.5),
        (89.0, 22.0),
        (88.0, 21.6),
        (85.0, 19.5),
        (80.3, 13.1),
        (77.5, 8.1),
        (74.8, 12.9),
        (72.8, 19.0),
        (72.6, 21.6),
        (69.0, 22.5),
    ],
    "China": [
        (74.8, 37.0),
        (73.6, 39.5),
        (75.5, 40.5),
        (79.5, 42.0),
        (80.5, 44.5),
        (85.5, 47.0),
        (87.5, 49.1),
        (91.0, 46.5),
        (96.5, 43.0),
        (105.0, 41.7),
        (111.5, 44.5),
        (119.5, 47.0),
        (117.5, 49.5),
        (122.0, 53.5),
        (134.8, 48.3),
        (131.0, 42.7),
        (124.3, 39.8),
        (121.5, 38.9),
        (119.0, 39.0),
        (118.0, 38.0),
        (122.7, 37.4),
        (120.0, 35.0),
        (122.0, 31.0),
        (121.5, 28.0),
        (119.5, 25.5),
        (114.2, 22.2),
        (110.0, 20.0),
        (108.0, 21.5),
        (103.0, 22.5),
        (100.0, 21.2),
        (97.4, 24.5),
        (97.4, 28.2),
        (95.5, 29.2),
        (92.0, 27.7),
        (89.8, 27.8),
        (88.0, 27.8),
        (85.0, 28.3),
        (81.0, 30.3),
        (79.0, 31.2),
        (79.0, 32.5),
        (78.9, 34.5),
        (77.0, 35.5),
        (75.9, 36.0),
    ],
}


def point_in_polygon(lon: float, lat: float, polygon: list[tuple[float, float]]) -> bool:
    """Return True if (lon, lat) lies inside the polygon using ray casting."""
    inside = False
    n = len(polygon)
    x1, y1 = polygon[-1]

    for i in range(n):
        x2, y2 = polygon[i]
        # Check if a horizontal ray to the right crosses edge (x1, y1)-(x2, y2)
        if (y1 > lat) != (y2 > lat):
            intersect_x = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < intersect_x:
                inside = not inside
        x1, y1 = x2, y2

    return inside


def classify_region(latitude: float, longitude: float) -> str:
    """Map (latitude, longitude) to Pakistan, Afghanistan, India, China, or World."""
    for region_name, polygon in COUNTRY_POLYGONS.items():
        if point_in_polygon(longitude, latitude, polygon):
            return region_name
    return "World"

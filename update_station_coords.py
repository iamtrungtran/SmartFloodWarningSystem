"""Cập nhật tọa độ trạm trong flood_warning.db (do main.py dùng INSERT OR IGNORE)."""

import os
import sqlite3
import sys

DB_PATH = os.getenv("DB_PATH", "flood_warning.db")

COORDS = {
    "ST_01": (16.059962, 108.211129),
    "ST_02": (16.0520, 108.2205),
    "ST_03": (16.0612, 108.2238),
    "station_danang_01": (16.060771, 108.217159),
}


def main() -> int:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    print("Trước khi sửa:")
    for sid, lat, lng in cur.execute(
        "SELECT station_id, latitude, longitude FROM stations ORDER BY station_id"
    ):
        print(f"  {sid:<20} {lat}, {lng}")

    missing = []
    for sid, (lat, lng) in COORDS.items():
        cur.execute(
            "UPDATE stations SET latitude = ?, longitude = ? WHERE station_id = ?",
            (lat, lng, sid),
        )
        if cur.rowcount == 0:
            missing.append(sid)

    conn.commit()

    print("\nSau khi sửa:")
    for sid, lat, lng in cur.execute(
        "SELECT station_id, latitude, longitude FROM stations ORDER BY station_id"
    ):
        print(f"  {sid:<20} {lat}, {lng}")

    conn.close()

    if missing:
        print(f"\nCảnh báo: không tìm thấy trạm trong DB: {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
